from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path
from django.shortcuts import redirect, render
from django.conf import settings
from django.conf.urls.static import static

from users.views import (
    login_template_view, logout_template_view,
    admin_dashboard, teacher_dashboard, student_dashboard, staff_dashboard
)


def health_check(request):
    return JsonResponse({'status': 'healthy'})


def gate_dashboard(request):
    """Gate operators use the SPA gate portal (JWT session required there).

    Previously redirected to staff_dashboard, which rejects user_type 'gate'
    and bounced the user back to login — an infinite loop."""
    return redirect('/static/HTML/gate-entry.html')


def registration_dashboard(request):
    """Registration staff use the SPA face-registration portal.

    Previously redirected to admin_dashboard (super-admin only) — same loop."""
    return redirect('/static/HTML/face-registration-new.html')


def frontend_index(request):
    """Serve the frontend index.html"""
    return render(request, 'index.html')


urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/health/', health_check),
    path('api/', include('users.urls')),
    path('api/', include('departments.urls')),
    path('api/', include('attendance.urls')),
    path('api/monitoring/', include('monitoring.urls')),

    # Frontend static files
    path('static/', include('django.contrib.staticfiles.urls')),

    # Frontend index - root URL
    path('', frontend_index, name='frontend'),

    # Template views (moved to /auth/ prefix)
    path('auth/login/', login_template_view, name='login'),
    path('auth/logout/', logout_template_view, name='logout'),
    path('auth/admin-dashboard/', admin_dashboard, name='admin_dashboard'),
    path('auth/teacher-dashboard/', teacher_dashboard, name='teacher_dashboard'),
    path('auth/student-dashboard/', student_dashboard, name='student_dashboard'),
    path('auth/staff-dashboard/', staff_dashboard, name='staff_dashboard'),
    path('auth/gate-dashboard/', gate_dashboard, name='gate_dashboard'),
    path('auth/registration-dashboard/', registration_dashboard, name='registration_dashboard'),
]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
