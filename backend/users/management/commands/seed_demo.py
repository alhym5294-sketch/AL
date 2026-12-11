"""Seed realistic demo data for local development and testing.

Idempotent: skips entities that already exist (matched by unique keys).
Run:  python manage.py seed_demo
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from departments.models import Branch, Department, Stage
from attendance.models import Schedule

User = get_user_model()

DEPARTMENTS = [
    ('cs', 'كلية علوم الحاسبات'),
    ('eng', 'كلية الهندسة'),
]

STAGES = {
    'cs': ['المرحلة الأولى', 'المرحلة الثانية', 'المرحلة الثالثة', 'المرحلة الرابعة'],
    'eng': ['المرحلة الأولى', 'المرحلة الثانية', 'المرحلة الثالثة', 'المرحلة الرابعة'],
}

BRANCHES = {
    'cs': ['أ', 'ب', 'ج'],
    'eng': ['أ', 'ب'],
}

TEACHERS = [
    ('t.ahmed', 'أحمد محمد علي', 'مدرس'),
    ('t.sara', 'سارة خالد إبراهيم', 'مدرس'),
    ('t.omar', 'عمر حسين صباح', 'مدرس'),
]

STUDENT_NAMES = [
    'علي حسين جاسم', 'مريم عبد الله', 'حسين كاظم نوح', 'فاطمة الزهراء عباس',
    'مصطفى شوقي سليم', 'زينب طلال عادل', 'كرار سليم محمد', 'هدى محمد أمين',
    'ياسين عمر خليل', 'رنا عباس حسين', 'آسر تجريبي محمد', 'سلمى تجريبية علي',
]

SUBJECTS = ['برمجة متقدمة', 'هياكل البيانات', 'الذكاء الاصطناعي', 'قواعد البيانات', 'شبكات الحاسوب']


class Command(BaseCommand):
    help = 'Seed demo departments/stages/branches/users/schedules for local testing'

    def handle(self, *args, **options):
        dept_map = {}
        for key, name in DEPARTMENTS:
            dept, _ = Department.objects.get_or_create(name=name)
            dept_map[key] = dept
        self.stdout.write(f'departments: {len(dept_map)}')

        stage_map = {}   # (dept_key, stage_name) -> Stage
        branch_map = {}  # (dept_key, branch_name) -> Branch
        for dkey, dept in dept_map.items():
            for sname in STAGES[dkey]:
                stage, _ = Stage.objects.get_or_create(department=dept, name=sname)
                stage_map[(dkey, sname)] = stage
            for bname in BRANCHES[dkey]:
                # branches belong to a stage — attach to first stage
                stage = stage_map[(dkey, STAGES[dkey][0])]
                branch, _ = Branch.objects.get_or_create(stage=stage, name=bname)
                branch_map[(dkey, bname)] = branch
        self.stdout.write(f'stages: {len(stage_map)}, branches: {len(branch_map)}')

        # Teachers — spread across departments/stages/branches
        teacher_users = []
        for i, (username, name, _role) in enumerate(TEACHERS):
            dkey = list(dept_map)[i % len(dept_map)]
            dept = dept_map[dkey]
            stage = stage_map[(dkey, STAGES[dkey][i % len(STAGES[dkey])])]
            branch = branch_map[(dkey, BRANCHES[dkey][i % len(BRANCHES[dkey])])]
            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    'name': name, 'user_type': 'teacher', 'email': f'{username}@muq.edu.iq',
                    'department': dept, 'stage': stage, 'branch': branch,
                    'code': f'TCH-{i+1:03d}',
                })
            if created:
                user.set_password('12345')
                user.save()
            teacher_users.append(user)
        self.stdout.write(f'teachers: {len(teacher_users)} (password: 12345)')

        # Students — 3 per (dept, first stage, each branch)
        students = []
        idx = 0
        for dkey, dept in dept_map.items():
            stage = stage_map[(dkey, STAGES[dkey][0])]
            for bname in BRANCHES[dkey]:
                branch = branch_map[(dkey, bname)]
                for n in range(3):
                    idx += 1
                    name = STUDENT_NAMES[(idx - 1) % len(STUDENT_NAMES)]
                    username = f'student{idx:02d}'
                    user, created = User.objects.get_or_create(
                        username=username,
                        defaults={
                            'name': f'{name} {idx}', 'user_type': 'student',
                            'email': f'{username}@muq.edu.iq',
                            'department': dept, 'stage': stage, 'branch': branch,
                            'code': f'STU-{idx:04d}',
                        })
                    if created:
                        user.set_password('12345')
                        user.save()
                    students.append(user)
        self.stdout.write(f'students: {len(students)} (password: 12345)')

        # Schedules — one per weekday for each teacher so every day has sessions
        days = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'saturday']
        times = ['09:00', '11:00', '13:00']
        created_schedules = 0
        for i, teacher in enumerate(teacher_users):
            dkey = list(dept_map)[i % len(dept_map)]
            dept = dept_map[dkey]
            stage = stage_map[(dkey, STAGES[dkey][i % len(STAGES[dkey])])]
            branch = branch_map[(dkey, BRANCHES[dkey][i % len(BRANCHES[dkey])])]
            for d_i, day in enumerate(days):
                for t_i, tstr in enumerate(times):
                    hh, mm = map(int, tstr.split(':'))
                    from datetime import time as dtime
                    _, created = Schedule.objects.get_or_create(
                        day=day, time=dtime(hh, mm), teacher=teacher,
                        defaults={
                            'subject': SUBJECTS[(i + d_i + t_i) % len(SUBJECTS)],
                            'department': dept, 'stage': stage, 'branch': branch,
                        })
                    created_schedules += int(created)
        self.stdout.write(f'schedules created: {created_schedules} (total: {Schedule.objects.count()})')

        self.stdout.write(self.style.SUCCESS('Demo seed complete.'))
