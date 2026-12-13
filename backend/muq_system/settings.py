"""
Django settings for muq_system project.

Configuration is environment-driven. See .env.example for the supported keys.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / '.env')


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


def env_list(name, default=''):
    return [item.strip() for item in os.environ.get(name, default).split(',') if item.strip()]


DEBUG = env_bool('DEBUG', False)  # Always False in production

SECRET_KEY = os.environ.get('SECRET_KEY', '')
if not SECRET_KEY:
    import secrets
    SECRET_KEY = secrets.token_urlsafe(50)

ALLOWED_HOSTS = env_list('ALLOWED_HOSTS', '*')
if not ALLOWED_HOSTS:
    ALLOWED_HOSTS = ['*']

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework.authtoken',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'users',
    'departments',
    'attendance',
    'monitoring',
]

AUTH_USER_MODEL = 'users.User'

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'muq_system.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates', BASE_DIR / 'static'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'muq_system.wsgi.application'

# --- Database -----------------------------------------------------------------
# DB_ENGINE=sqlite for local development, DB_ENGINE=postgresql for deployment.
DB_ENGINE = os.environ.get('DB_ENGINE', 'sqlite').strip().lower()

def parse_database_url(url):
    """Parse DATABASE_URL into Django database configuration"""
    import urllib.parse
    parsed = urllib.parse.urlparse(url)
    return {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': parsed.path[1:] if parsed.path else 'muq_system',
        'USER': parsed.username or 'postgres',
        'PASSWORD': parsed.password or '',
        'HOST': parsed.hostname or 'localhost',
        'PORT': parsed.port or 5432,
    }

if DB_ENGINE == 'sqlite':
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': str(BASE_DIR / 'db.sqlite3'),
        }
    }
elif DB_ENGINE == 'postgresql':
    # Check for DATABASE_URL first (Railway and other platforms)
    database_url = os.environ.get('DATABASE_URL')
    if database_url:
        DATABASES = {
            'default': parse_database_url(database_url)
        }
    else:
        # Fall back to individual environment variables
        DATABASES = {
            'default': {
                'ENGINE': 'django.db.backends.postgresql',
                'NAME': os.environ.get('DB_NAME', 'muq_system'),
                'USER': os.environ.get('DB_USER', 'postgres'),
                'PASSWORD': os.environ.get('DB_PASSWORD', ''),
                'HOST': os.environ.get('DB_HOST', 'localhost'),
                'PORT': os.environ.get('DB_PORT', '5432'),
                'CONN_MAX_AGE': int(os.environ.get('DB_CONN_MAX_AGE', '60')),
            }
        }
else:
    raise RuntimeError(f'Unsupported DB_ENGINE: {DB_ENGINE!r} (expected sqlite or postgresql)')

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# --- Auth / API ---------------------------------------------------------------
from datetime import timedelta

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': int(os.environ.get('API_PAGE_SIZE', '100')),
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle'
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '100/day',
        # Dashboards poll read endpoints continuously (events every 15s,
        # stats/health during monitoring) — 1000/day throttled real usage.
        'user': '10000/day',
        'login': '5/minute',  # Specific rate for login attempts
        'face': '120/minute',  # Face endpoints run the model server-side — cap bursts
        'monitoring': '30/minute',  # YOLO inference per uploaded frame/video
    }
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(hours=int(os.environ.get('JWT_ACCESS_TOKEN_HOURS', '24'))),  # Extended to 24 hours
    'REFRESH_TOKEN_LIFETIME': timedelta(days=int(os.environ.get('JWT_REFRESH_TOKEN_DAYS', '30'))),  # Extended to 30 days
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'ALGORITHM': 'HS256',
    'SIGNING_KEY': SECRET_KEY,
    'AUTH_HEADER_TYPES': ('Bearer',),
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'user_id',
    'AUTH_TOKEN_CLASSES': ('rest_framework_simplejwt.tokens.AccessToken',),
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# --- CORS ---------------------------------------------------------------------
CORS_ALLOWED_ORIGINS = env_list('CORS_ALLOWED_ORIGINS')
CORS_ALLOWED_ORIGIN_REGEXES = env_list('CORS_ALLOWED_ORIGIN_REGEXES')
# Broad origins are permitted only in debug mode; deployments must list them.
CORS_ALLOW_ALL_ORIGINS = DEBUG and env_bool('CORS_ALLOW_ALL_ORIGINS', False)
CORS_ALLOW_CREDENTIALS = env_bool('CORS_ALLOW_CREDENTIALS', True)  # Enable credentials for JWT

# Add localhost origins for development
if DEBUG:
    CORS_ALLOWED_ORIGINS.extend(['http://127.0.0.1:58272', 'http://localhost:58272'])
else:
    # For Railway/production, allow the Railway domain
    if not CORS_ALLOWED_ORIGINS:
        CORS_ALLOWED_ORIGINS = ['https://*.railway.app']
    # Add Railway-specific origins if not already present
    railway_origins = ['https://muqai.up.railway.app', 'https://*.railway.app']
    for origin in railway_origins:
        if origin not in CORS_ALLOWED_ORIGINS:
            CORS_ALLOWED_ORIGINS.append(origin)

# --- CSRF --------------------------------------------------------------------
# Allow browser preview and localhost in development
CSRF_TRUSTED_ORIGINS = env_list('CSRF_TRUSTED_ORIGINS')
if DEBUG:
    CSRF_TRUSTED_ORIGINS.extend(['http://127.0.0.1:53766', 'http://localhost:53766'])
    CSRF_TRUSTED_ORIGINS.extend(['http://127.0.0.1:58272', 'http://localhost:58272'])
    CSRF_COOKIE_SECURE = False
    SESSION_COOKIE_SECURE = False
else:
    # For Railway/production, add Railway domain to CSRF trusted origins
    railway_origins = ['https://muqai.up.railway.app', 'https://*.railway.app']
    for origin in railway_origins:
        if origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(origin)
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_SECURE = True

# --- Static / media -----------------------------------------------------------
STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']
MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

# --- i18n ---------------------------------------------------------------------
LANGUAGE_CODE = os.environ.get('LANGUAGE_CODE', 'ar')
TIME_ZONE = os.environ.get('TIME_ZONE', 'Asia/Baghdad')
USE_I18N = True
USE_TZ = True

# --- Sessions / security ------------------------------------------------------
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = env_bool('SESSION_EXPIRE_AT_BROWSER_CLOSE', True)
SESSION_COOKIE_AGE = int(os.environ.get('SESSION_COOKIE_AGE', '28800'))

if not DEBUG:
    SECURE_HSTS_SECONDS = int(os.environ.get('SECURE_HSTS_SECONDS', '31536000'))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_SSL_REDIRECT = env_bool('SECURE_SSL_REDIRECT', True)
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

EMAIL_BACKEND = os.environ.get(
    'EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend'
)

# --- Warm up monitoring models on startup (production) ----------------------
# Preload YOLO models in background to avoid 502 timeouts on first predict request
if not DEBUG:
    import threading
    def _warm_monitoring_models():
        try:
            from monitoring.pretrained_models import warm_models_async
            warm_models_async()
        except Exception:
            pass  # Ignore errors during warmup
    threading.Thread(target=_warm_monitoring_models, daemon=True).start()
