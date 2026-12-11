import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from attendance.models import Attendance, Schedule
from users.models import FaceProfile, FaceSample

User = get_user_model()


def make_client(user=None):
    client = APIClient()
    if user:
        refresh = RefreshToken.for_user(user)
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')
    return client


def _today_code():
    import calendar
    return calendar.day_name[timezone.localtime().date().weekday()].lower()


def _time_in(delta_minutes):
    """Local time `delta_minutes` from now, as datetime.time (may cross midnight)."""
    return (timezone.localtime() + datetime.timedelta(minutes=delta_minutes)).time()


class GatePermissionTests(TestCase):
    """Gate audit endpoints must reject students — they expose staff movement."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='admin', password='Strong-Pass-2026!', name='admin',
            user_type=User.UserType.ADMIN, is_superuser=True, is_staff=True)
        self.gate = User.objects.create_user(
            username='gate1', password='Strong-Pass-2026!', name='gate',
            user_type=User.UserType.GATE)
        self.student = User.objects.create_user(
            username='s1', password='Strong-Pass-2026!', name='s1',
            user_type=User.UserType.STUDENT)

    def test_gate_endpoints_deny_students(self):
        client = make_client(self.student)
        for url in ('/api/schedule/today/', '/api/attendance/face-summary/',
                    '/api/attendance/face-attempts/', '/api/attendance/gate-log/'):
            self.assertEqual(client.get(url).status_code, 403, url)

    def test_gate_endpoints_allow_gate_and_admin(self):
        for user in (self.gate, self.admin):
            client = make_client(user)
            self.assertEqual(client.get('/api/schedule/today/').status_code, 200)
            self.assertEqual(client.get('/api/attendance/gate-log/').status_code, 200)

    def test_gate_operation_denies_students(self):
        client = make_client(self.student)
        response = client.post('/api/attendance/gate-operation/',
                               {'operation': 'entry'}, format='json')
        self.assertEqual(response.status_code, 403)


class SelfAttendanceTests(TestCase):
    """Students must not self-report attendance — only the face gate counts."""

    def setUp(self):
        self.student = User.objects.create_user(
            username='s1', password='Strong-Pass-2026!', name='s1',
            user_type=User.UserType.STUDENT)
        self.staff = User.objects.create_user(
            username='sec1', password='Strong-Pass-2026!', name='sec',
            user_type=User.UserType.SECURITY)

    def _payload(self, user):
        today = timezone.localtime().date()
        return {'person': user.pk, 'date': str(today),
                'time': '10:00', 'status': 'present'}

    def test_student_cannot_self_attend(self):
        response = make_client(self.student).post(
            '/api/attendance/', self._payload(self.student), format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Attendance.objects.count(), 0)

    def test_staff_can_self_attend(self):
        response = make_client(self.staff).post(
            '/api/attendance/', self._payload(self.staff), format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Attendance.objects.filter(person=self.staff).count(), 1)


class FaceCheckinWindowTests(TestCase):
    """face-checkin enforces the real session window and late status."""

    EMBEDDING = [0.1] * 512  # identical vector -> cosine 1.0 -> always matches

    def setUp(self):
        self.operator = User.objects.create_user(
            username='gate1', password='Strong-Pass-2026!', name='gate',
            user_type=User.UserType.GATE)
        self.person = User.objects.create_user(
            username='st1', password='Strong-Pass-2026!', name='student',
            user_type=User.UserType.STUDENT)
        profile = FaceProfile.objects.create(person=self.person)
        FaceSample.objects.create(profile=profile, embedding=self.EMBEDDING,
                                  pose='front', quality_score=0.9)
        self.client = make_client(self.operator)

    def _schedule(self, start_minutes_from_now):
        return Schedule.objects.create(
            day=_today_code(), time=_time_in(start_minutes_from_now),
            subject='Math', teacher=self.operator)

    def _checkin(self, schedule_id=None):
        data = {'embedding': self.EMBEDDING}
        if schedule_id is not None:
            data['schedule'] = schedule_id
        return self.client.post('/api/attendance/face-checkin/', data, format='json')

    def test_schedule_today_reports_real_phase(self):
        schedule = self._schedule(30)  # opens in 30 min
        data = self.client.get('/api/schedule/today/').json()
        item = next(r for r in data['results'] if r['id'] == schedule.id)
        self.assertEqual(item['phase'], 'before_open')
        self.assertFalse(item['already_recorded'])
        self.assertTrue(item['open_from'])
        self.assertTrue(item['open_until'])

    def test_checkin_rejected_before_open(self):
        schedule = self._schedule(30)
        response = self._checkin(schedule.id)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['matched'])

    def test_checkin_rejected_after_close(self):
        # Guard: near midnight "3h ago" can cross into yesterday — skip then.
        now = timezone.localtime()
        if now.hour < 4:
            self.skipTest('too close to midnight for a stable -3h window')
        schedule = self._schedule(-180)  # closed 1h ago (2h session)
        response = self._checkin(schedule.id)
        self.assertEqual(response.status_code, 400)

    def test_checkin_marks_late_after_grace(self):
        now = timezone.localtime()
        if now.hour == 0 and now.minute < 40:
            self.skipTest('session start would cross midnight')
        schedule = self._schedule(-30)  # open 30 min ago > 15 min grace
        response = self._checkin(schedule.id)
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertTrue(data['matched'])
        self.assertEqual(data['attendance']['status'], 'late')
        self.assertEqual(Attendance.objects.get().source, 'face')

    def test_checkin_present_within_grace(self):
        now = timezone.localtime()
        if now.hour == 0 and now.minute < 20:
            self.skipTest('session start would cross midnight')
        schedule = self._schedule(-5)  # open 5 min ago < 15 min grace
        response = self._checkin(schedule.id)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['attendance']['status'], 'present')

    def test_duplicate_checkin_same_session_is_idempotent(self):
        now = timezone.localtime()
        if now.hour == 0 and now.minute < 20:
            self.skipTest('session start would cross midnight')
        schedule = self._schedule(-5)
        first = self._checkin(schedule.id)
        second = self._checkin(schedule.id)
        self.assertTrue(first.json()['created'])
        self.assertFalse(second.json()['created'])
        self.assertIn('مسجل', second.json()['reason'])
        self.assertEqual(Attendance.objects.count(), 1)

    def test_checkin_without_schedule_still_works(self):
        response = self._checkin()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['matched'])
        self.assertIsNone(Attendance.objects.get().schedule)
