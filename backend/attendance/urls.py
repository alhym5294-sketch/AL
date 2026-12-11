from django.urls import include, path
from rest_framework.routers import SimpleRouter

from .views import (
    AttendanceViewSet, ScheduleViewSet,
    schedule_today, attendance_face_summary,
    attendance_face_checkin, attendance_face_attempts,
    gate_operation, gate_operation_log
)

router = SimpleRouter()
router.register(r'attendance', AttendanceViewSet, basename='attendance')
router.register(r'schedule', ScheduleViewSet, basename='schedule')

urlpatterns = [
    # Function routes FIRST — otherwise the router's <pk> patterns
    # (attendance/face-checkin/, schedule/today/, ...) shadow them.

    # Gate portal endpoints
    path('schedule/today/', schedule_today, name='schedule-today'),
    path('attendance/face-summary/', attendance_face_summary, name='attendance-face-summary'),
    path('attendance/face-checkin/', attendance_face_checkin, name='attendance-face-checkin'),
    path('attendance/face-attempts/', attendance_face_attempts, name='attendance-face-attempts'),

    # Gate entry/exit endpoints
    path('attendance/gate-operation/', gate_operation, name='gate-operation'),
    path('attendance/gate-log/', gate_operation_log, name='gate-log'),

    path('', include(router.urls)),
]
