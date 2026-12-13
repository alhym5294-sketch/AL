from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model

User = get_user_model()

class Command(BaseCommand):
    help = 'Create a custom user with specified credentials'

    def add_arguments(self, parser):
        parser.add_argument('--username', type=str, required=True, help='Username')
        parser.add_argument('--password', type=str, required=True, help='Password')
        parser.add_argument('--name', type=str, required=True, help='Full name')
        parser.add_argument('--user_type', type=str, default='admin', help='User type (admin, teacher, student, etc.)')

    def handle(self, *args, **options):
        username = options['username']
        password = options['password']
        name = options['name']
        user_type = options['user_type']

        # Check if user already exists
        if User.objects.filter(username=username).exists():
            self.stdout.write(self.style.WARNING(f'User "{username}" already exists.'))
            return

        # Create user
        user = User.objects.create_user(
            username=username,
            password=password,
            name=name,
            user_type=user_type,
            is_superuser=(user_type == 'admin'),
            is_staff=(user_type == 'admin'),
            is_active=True
        )

        self.stdout.write(self.style.SUCCESS(f'Successfully created user: {username} ({user_type})'))
