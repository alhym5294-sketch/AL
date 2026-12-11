from rest_framework import viewsets, permissions
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from django.utils import timezone
from datetime import datetime, timedelta

from users.permissions import IsSuperAdminOrReadOnly
from users.throttles import FaceRateThrottle

from .models import Attendance, Schedule, GateEntryExit, FaceMatchAttempt
from .serializers import AttendanceSerializer, ScheduleSerializer, GateEntryExitSerializer
from .attempts import log_face_attempt

# Lecture session window: a schedule slot stays open for check-in from its
# start time until SESSION_DURATION later; arrivals after LATE_GRACE are 'late'.
# Both are env-tunable (ATTENDANCE_SESSION_HOURS / ATTENDANCE_LATE_GRACE_MINUTES).
import os
SESSION_DURATION = timedelta(hours=float(os.environ.get('ATTENDANCE_SESSION_HOURS', '2')))
LATE_GRACE = timedelta(minutes=float(os.environ.get('ATTENDANCE_LATE_GRACE_MINUTES', '15')))


def _session_window(schedule, day):
    """Aware (open_dt, close_dt) for a schedule on a given date."""
    import datetime as _dt
    tz = timezone.get_current_timezone()
    open_dt = _dt.datetime.combine(day, schedule.time, tzinfo=tz)
    return open_dt, open_dt + SESSION_DURATION


class AttendanceViewSet(viewsets.ModelViewSet):
    """Attendance is private per person: students see their own record, a super
    admin sees everything, a teacher sees only lectures they teach.
    
    SECURITY: Only super admins can edit or delete attendance records.
    Teachers can only create new records. Students can only read their own records."""

    serializer_class = AttendanceSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        qs = Attendance.objects.select_related('person')
        if user.is_super_admin:
            return qs
        if user.user_type == user.UserType.TEACHER:
            # Attendance linked to a lecture this teacher teaches
            return qs.filter(schedule__teacher=user).distinct()
        return qs.filter(person=user)

    def get_permissions(self):
        """Lock edit/delete operations to super admins only"""
        if self.action in ['update', 'partial_update', 'destroy']:
            return [permissions.IsAuthenticated(), IsSuperAdminOrReadOnly()]
        return [permissions.IsAuthenticated()]

    def perform_create(self, serializer):
        user = self.request.user
        person = serializer.validated_data.get('person')

        if user.is_super_admin:
            serializer.save(recorded_by=user)
            return
        # Self check-in: staff may record their own attendance. Students are
        # excluded — their attendance must come through the face gate, which
        # enforces session windows and face matching; a direct API POST would
        # let them mark themselves present at any time.
        if (person is not None and person.pk == user.pk
                and user.user_type != user.UserType.STUDENT):
            serializer.save(recorded_by=user)
            return
        if user.user_type != user.UserType.TEACHER:
            raise PermissionDenied('تسجيل الحضور يتطلب صلاحيات المدرس أو المشرف.')
        if person is None or not self._teacher_shares_class(user, person):
            raise PermissionDenied('لا يمكنك تسجيل حضور من خارج محاضراتك.')
        serializer.save(recorded_by=user)

    def perform_update(self, serializer):
        """Only super admins can update attendance records"""
        if not self.request.user.is_super_admin:
            raise PermissionDenied('تعديل سجلات الحضور متاح للمشرفين فقط.')
        serializer.save()

    def perform_destroy(self, instance):
        """Only super admins can delete attendance records"""
        if not self.request.user.is_super_admin:
            raise PermissionDenied('حذف سجلات الحضور متاح للمشرفين فقط.')
        instance.delete()

    @staticmethod
    def _teacher_shares_class(teacher, person):
        """A teacher may record only members of a class they actually teach:
        every schedule dimension the teacher holds must match the person."""
        for schedule in teacher.taught_classes.all():
            if person.department_id != schedule.department_id:
                continue
            if person.stage_id != schedule.stage_id:
                continue
            if person.branch_id != schedule.branch_id:
                continue
            return True
        return False


class ScheduleViewSet(viewsets.ModelViewSet):
    serializer_class = ScheduleSerializer
    permission_classes = [IsSuperAdminOrReadOnly]

    def get_queryset(self):
        user = self.request.user
        qs = Schedule.objects.select_related('teacher', 'department', 'stage', 'branch')
        if user.is_super_admin:
            return qs
        if user.user_type == user.UserType.TEACHER:
            return qs.filter(teacher=user)
        return qs


# Gate portal endpoints expose staff movement logs and session schedules —
# students have no business reading them. Everything except 'student' passes.
GATE_STAFF_TYPES = {
    'admin', 'teacher', 'administrative', 'security', 'service',
    'gate', 'registration',
}


def _require_gate_staff(request):
    user = request.user
    if user.is_super_admin or getattr(user, 'is_superuser', False):
        return
    utype = getattr(user.user_type, 'value', user.user_type)
    if utype not in GATE_STAFF_TYPES:
        raise PermissionDenied('بوابة الدخول متاحة للموظفين وأجهزة البوابة فقط.')


# ============ Gate Portal API Endpoints ============

def _resolve_face_embedding(request, *, endpoint='', schedule=None, created_by=None):
    """Get a face embedding from the request.

    Two input modes:
    - multipart 'image' file -> run the smart model (InsightFace) server-side
    - JSON 'embedding' list  -> 128-d legacy or 512-d ArcFace vector

    Returns (embedding, error_response). error_response is a Response or None.
    Failed analyses are written to the FaceMatchAttempt audit log.
    """
    from users import face_engine

    def fail(result, reason, extra=None):
        log_face_attempt(endpoint=endpoint, result=result, reason=reason,
                         schedule=schedule, created_by=created_by)
        payload = {'matched': False, 'saved': False, 'reason': reason}
        if extra:
            payload.update(extra)
        return None, Response(payload, status=200)

    image_file = request.FILES.get('image')
    if image_file is not None:
        analysis = face_engine.analyze_frame(image_file.read())
        if not analysis.get('success'):
            return fail('invalid', analysis.get('reason', 'فشل تحليل الصورة'))
        if not analysis.get('face_detected'):
            return fail('no_face', analysis.get('reason', 'لم يتم اكتشاف وجه'),
                        {'quality': {'valid': False}})
        quality = analysis.get('quality') or {}
        if quality.get('valid') is False:
            return fail('invalid', quality.get('reason') or 'جودة الصورة منخفضة',
                        {'quality': quality})
        return analysis.get('embedding'), None

    embedding = request.data.get('embedding')
    if embedding:
        if len(embedding) not in (128, 512):
            log_face_attempt(endpoint=endpoint, result='invalid',
                             reason='أبعاد التضمين غير صالحة',
                             schedule=schedule, created_by=created_by)
            return None, Response({'error': 'Embedding must be 128 or 512-dimensional'},
                                  status=400)
        return embedding, None

    return None, Response({'error': 'الصورة أو التضمين (embedding) مطلوب'}, status=400)


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated])
def schedule_today(request):
    """Get today's schedules for gate portal"""
    _require_gate_staff(request)
    # Local time governs "today" — the gate operator works in local time.
    now = timezone.localtime()
    today = now.date()
    # Schedule.day stores English choice values ('monday', ...).
    # calendar.day_name is locale-independent (strftime('%A') can return
    # localized names on non-English Windows systems).
    import calendar
    day_name = calendar.day_name[today.weekday()].lower()

    schedules = Schedule.objects.filter(day=day_name).select_related(
        'teacher', 'department', 'stage', 'branch'
    )

    server_time = now.strftime('%H:%M:%S')

    # Which schedules already have attendance records today
    recorded_ids = set(
        Attendance.objects.filter(date=today, schedule__in=schedules)
        .values_list('schedule_id', flat=True))

    results = []
    for schedule in schedules:
        open_dt, close_dt = _session_window(schedule, today)
        if now < open_dt:
            phase = 'before_open'
        elif now < close_dt:
            phase = 'open'
        else:
            phase = 'closed'
        results.append({
            'id': schedule.id,
            'subject': schedule.subject,
            'time': str(schedule.time),
            'day': schedule.day,
            'teacher': schedule.teacher.name,
            'department': schedule.department.name if schedule.department else None,
            'stage': schedule.stage.name if schedule.stage else None,
            'branch': schedule.branch.name if schedule.branch else None,
            'phase': phase,
            'open_from': open_dt.strftime('%H:%M'),
            'open_until': close_dt.strftime('%H:%M'),
            'already_recorded': schedule.id in recorded_ids,
        })
    
    return Response({
        'day': today.strftime('%Y-%m-%d'),
        'server_time': server_time,
        'results': results
    })


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated])
def attendance_face_summary(request):
    """Get face attendance summary for today — real counts from the
    FaceMatchAttempt audit log and the Attendance.source field."""
    _require_gate_staff(request)
    today = timezone.localtime().date()

    attendance_qs = Attendance.objects.filter(date=today)
    present = attendance_qs.filter(status='present').count()
    late = attendance_qs.filter(status='late').count()
    absent = attendance_qs.filter(status='absent').count()

    attempts = FaceMatchAttempt.objects.filter(created_at__date=today)
    unknown = attempts.filter(result='unknown').count()
    invalid = attempts.filter(result__in=('invalid', 'no_face')).count()

    return Response({
        'date': today.strftime('%Y-%m-%d'),
        'present': present,
        'late': late,
        'absent': absent,
        'face_records': attendance_qs.filter(source='face').count(),
        'manual_records': attendance_qs.filter(source='manual').count(),
        'unknown_faces': unknown,
        'invalid_samples': invalid,
    })


@api_view(['POST'])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([FaceRateThrottle])
def attendance_face_checkin(request):
    """Face check-in endpoint for gate portal — image or embedding input."""
    from users.models import User
    from users import face_matching

    schedule_id = request.data.get('schedule')
    location = request.data.get('location', 'البوابة الرئيسية')

    # Schedule link is optional — gate check-in records the person even
    # when the operator has not picked a session (schedule is nullable).
    schedule = None
    if schedule_id:
        try:
            schedule = Schedule.objects.get(pk=schedule_id)
        except Schedule.DoesNotExist:
            return Response({'error': 'Schedule not found'}, status=404)

        # Enforce the session window server-side (the UI promises rejection
        # outside open_from..open_until).
        now = timezone.localtime()
        open_dt, close_dt = _session_window(schedule, now.date())
        if now < open_dt:
            return Response({
                'matched': False, 'saved': False,
                'reason': f'لم تبدأ نافذة الجلسة ({open_dt.strftime("%H:%M")})',
                'window': {'open_from': open_dt.strftime('%H:%M'),
                           'open_until': close_dt.strftime('%H:%M')}
            }, status=400)
        if now >= close_dt:
            return Response({
                'matched': False, 'saved': False,
                'reason': f'انتهت نافذة الجلسة ({close_dt.strftime("%H:%M")})',
                'window': {'open_from': open_dt.strftime('%H:%M'),
                           'open_until': close_dt.strftime('%H:%M')}
            }, status=400)

    embedding, error = _resolve_face_embedding(
        request, endpoint='face-checkin', schedule=schedule, created_by=request.user)
    if error is not None:
        return error

    match = face_matching.match_embedding(embedding)
    best_match = match.get('person')
    best_distance = match.get('distance')

    if not match.get('matched') or best_match is None:
        log_face_attempt(endpoint='face-checkin', result='unknown',
                         reason=match.get('reason', 'وجه غير معروف'),
                         schedule=schedule, distance=best_distance,
                         similarity=match.get('similarity'),
                         metric=match.get('metric'), created_by=request.user)
        return Response({
            'matched': False,
            'saved': False,
            'reason': match.get('reason', 'وجه غير معروف'),
            'distance': best_distance,
            'similarity': match.get('similarity')
        })

    person = best_match

    # Check if attendance already recorded for this person today in this
    # session — different sessions the same day are separate records.
    today = timezone.localtime().date()
    existing = Attendance.objects.filter(
        person=person,
        date=today,
        schedule=schedule,
        location=location
    ).first()
    
    log_face_attempt(endpoint='face-checkin', result='matched',
                     reason='الحضور مسجل مسبقاً' if existing else '',
                     person=person, schedule=schedule,
                     distance=best_distance, similarity=match.get('similarity'),
                     metric=match.get('metric'), created_by=request.user)

    if existing:
        return Response({
            'matched': True,
            'saved': False,
            'created': False,
            'person': {
                'id': person.id,
                'name': person.name,
                'user_type': person.user_type,
                'code': person.code
            },
            'attendance': {
                'id': existing.id,
                'status': existing.status,
                'time': str(existing.time)
            },
            'reason': 'الحضور مسجل مسبقاً'
        })

    # Late = check-in after the session start + grace period
    now = timezone.localtime()
    status = 'present'
    if schedule is not None:
        open_dt, _ = _session_window(schedule, now.date())
        if now >= open_dt + LATE_GRACE:
            status = 'late'

    # Create attendance record
    attendance = Attendance.objects.create(
        person=person,
        schedule=schedule,
        date=now.date(),
        time=now.time(),
        status=status,
        source='face',
        location=location,
        recorded_by=request.user
    )
    
    return Response({
        'matched': True,
        'saved': True,
        'created': True,
        'operation_id': str(attendance.id),  # Simplified
        'person': {
            'id': person.id,
            'name': person.name,
            'user_type': person.user_type,
            'code': person.code
        },
        'attendance': {
            'id': attendance.id,
            'status': attendance.status,
            'time': str(attendance.time)
        }
    })


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated])
def attendance_face_attempts(request):
    """Real face-recognition attempt log from FaceMatchAttempt."""
    _require_gate_staff(request)
    today = request.query_params.get('today') == '1'
    try:
        limit = min(max(int(request.query_params.get('limit', 30)), 1), 500)
    except (TypeError, ValueError):
        limit = 30

    qs = FaceMatchAttempt.objects.select_related('person').order_by('-created_at')

    if today:
        qs = qs.filter(created_at__date=timezone.localtime().date())

    qs = qs[:limit]

    results = []
    for attempt in qs:
        results.append({
            'created_at': attempt.created_at.isoformat(),
            'result': attempt.result,
            'result_display': attempt.get_result_display(),
            'reason': attempt.reason,
            'best_distance': attempt.distance,
            'endpoint': attempt.endpoint,
            'person': attempt.person.name if attempt.person else 'غير معروف'
        })

    return Response({
        'results': results
    })


@api_view(['POST'])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([FaceRateThrottle])
def gate_operation(request):
    """Handle gate entry/exit operations — image frame or embedding input."""
    _require_gate_staff(request)
    from users.models import User
    from users import face_matching

    operation = request.data.get('operation', 'entry')
    location = request.data.get('location', 'البوابة الرئيسية')

    if operation not in ['entry', 'exit']:
        return Response({'error': 'Invalid operation type'}, status=400)

    embedding, error = _resolve_face_embedding(
        request, endpoint='gate-operation', created_by=request.user)
    if error is not None:
        return error

    match = face_matching.match_embedding(embedding)
    best_match = match.get('person')
    best_distance = match.get('distance')

    if not match.get('matched') or best_match is None:
        log_face_attempt(endpoint='gate-operation', result='unknown',
                         reason=match.get('reason', 'وجه غير معروف'),
                         distance=best_distance, similarity=match.get('similarity'),
                         metric=match.get('metric'), created_by=request.user)
        return Response({
            'matched': False,
            'saved': False,
            'reason': match.get('reason', 'وجه غير معروف'),
            'distance': best_distance,
            'similarity': match.get('similarity')
        })

    person = best_match
    log_face_attempt(endpoint='gate-operation', result='matched',
                     person=person, distance=best_distance,
                     similarity=match.get('similarity'),
                     metric=match.get('metric'), created_by=request.user)

    # Create gate entry/exit record
    gate_record = GateEntryExit.objects.create(
        person=person,
        operation=operation,
        location=location,
        verified_by_face=True
    )

    return Response({
        'matched': True,
        'saved': True,
        'operation_id': str(gate_record.id),
        'person': {
            'id': person.id,
            'name': person.name,
            'user_type': person.user_type,
            'code': person.code
        },
        'operation': operation,
        'timestamp': gate_record.timestamp.isoformat()
    })


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated])
def gate_operation_log(request):
    """Get gate entry/exit log"""
    _require_gate_staff(request)
    today = request.query_params.get('today') == '1'
    try:
        limit = min(max(int(request.query_params.get('limit', 50)), 1), 500)
    except (TypeError, ValueError):
        limit = 50

    qs = GateEntryExit.objects.select_related('person').order_by('-timestamp')

    if today:
        today_date = timezone.now().date()
        qs = qs.filter(timestamp__date=today_date)

    qs = qs[:limit]

    serializer = GateEntryExitSerializer(qs, many=True)
    return Response({
        'results': serializer.data
    })
