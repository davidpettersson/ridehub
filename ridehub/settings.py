import os
import sys
from pathlib import Path

import sentry_sdk
from celery.schedules import crontab

from sentry_sdk.integrations.django import DjangoIntegration
from sentry_sdk.integrations.celery import CeleryIntegration

from ridehub.database_config import heroku_database, testing_database
from ridehub.redaction import SENSITIVE_QUERY_PARAMS, redact
from ridehub.redis_url import cache_redis_url

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY_FOR_DEVELOPMENT = 'not-so-secret-default-for-development'
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', SECRET_KEY_FOR_DEVELOPMENT)

IS_HEROKU_APP = "DYNO" in os.environ and "CI" not in os.environ

WEB_HOST = os.environ.get('WEB_HOST', 'obcrides.ca')

RWGPS_ORG_SLUG = os.environ.get('RWGPS_ORG_SLUG', '3471-ottawa-bicycle-club')

if IS_HEROKU_APP:
    ALLOWED_HOSTS = [WEB_HOST] + [
        h.strip() for h in os.environ.get('EXTRA_ALLOWED_HOSTS', '').split(',') if h.strip()
    ]
    SECURE_SSL_REDIRECT = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 365
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    DEBUG = False
    assert SECRET_KEY != SECRET_KEY_FOR_DEVELOPMENT
else:
    ALLOWED_HOSTS = [".localhost", "127.0.0.1", "[::1]", "0.0.0.0", "[::]"]
    DEBUG = True

WAFFLE_OVERRIDE = True

DATA_UPLOAD_MAX_NUMBER_FIELDS = 10000

REGISTRATION_VISIBILITY_HOURS = 72

INSTALLED_APPS = [
    'whitenoise.runserver_nostatic',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django_cotton',
    'django_celery_beat',
    'phonenumber_field',
    'waffle',
    'behave_django',
    'django_gravatar',
    'django_prose_editor',
    'django_tables2',
    'django_filters',
    'adminsortable2',
    'colorfield',
    'markdownx',
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.microsoft',
    'backoffice',
    'membership',
    'content',
    'audit',
    'agents',
    'web',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'waffle.middleware.WaffleMiddleware',
    'agents.middleware.AgentTrackingMiddleware',
]

AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend',
    'sesame.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]

SESAME_MAX_AGE = 60 * 15
SESAME_ONE_TIME = os.environ.get('SESAME_ONE_TIME') is not None

SESSION_COOKIE_AGE = 60 * 60 * 24 * 90
SESSION_SAVE_EVERY_REQUEST = True

LOGIN_REDIRECT_URL = "/profile"
LOGIN_URL = "/login/"

if IS_HEROKU_APP:
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
    EMAIL_HOST = os.environ.get('EMAIL_HOST', None)
    EMAIL_PORT = 587
    EMAIL_USE_TLS = True
    EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', None)
    EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', None)
    EMAIL_FROM = os.environ.get('EMAIL_FROM', None)
else:
    EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
    EMAIL_FROM = 'noreply@noreply'

EMAIL_TIMEOUT = 15

DJANGO_TABLES2_TEMPLATE = 'django_tables2/bootstrap5.html'

ROOT_URLCONF = 'ridehub.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'web.context_processors.version_info',
            ],
        },
    },
]

WSGI_APPLICATION = 'ridehub.wsgi.application'

if IS_HEROKU_APP:
    DATABASES = {
        "default": heroku_database(),
    }
elif os.environ.get("TEST_DATABASE_URL"):
    DATABASES = {
        "default": testing_database(),
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'America/Toronto'

USE_I18N = True

USE_TZ = True

STATIC_ROOT = BASE_DIR / "staticfiles"
STATIC_URL = "static/"

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

SENTRY_DSN = os.environ.get('SENTRY_DSN', None)


def _sentry_traces_sample_rate() -> float:
    try:
        return float(os.environ.get('SENTRY_TRACES_SAMPLE_RATE', '0.1'))
    except (TypeError, ValueError):
        return 0.1


def _scrub_sentry_log(log, hint):
    return redact(log)


def _scrub_sentry_event(event, hint):
    event = redact(event)
    request = event.get('request')
    if not request:
        return event

    query = request.get('query_string') or ''
    if any(param in query for param in SENSITIVE_QUERY_PARAMS):
        request['query_string'] = '[Filtered]'

    url = request.get('url') or ''
    if '?' in url and any(param in url for param in SENSITIVE_QUERY_PARAMS):
        request['url'] = url.split('?', 1)[0]

    headers = request.get('headers')
    if isinstance(headers, dict):
        request['headers'] = {
            name: value.split('?', 1)[0] if name.lower() == 'referer' and isinstance(value, str) else value
            for name, value in headers.items()
        }

    return event


def _sentry_integrations():
    return [DjangoIntegration(), CeleryIntegration(monitor_beat_tasks=True)]


def _sentry_options() -> dict:
    return {
        'dsn': SENTRY_DSN,
        'send_default_pii': False,
        'max_request_body_size': 'never',
        'include_local_variables': False,
        'traces_sample_rate': _sentry_traces_sample_rate(),
        'integrations': _sentry_integrations(),
        'release': os.environ.get('HEROKU_RELEASE_VERSION', 'unknown'),
        'before_send': _scrub_sentry_event,
        'before_send_transaction': _scrub_sentry_event,
        'before_send_log': _scrub_sentry_log,
        '_experiments': {
            'enable_logs': True,
        },
    }


if SENTRY_DSN:
    sentry_sdk.init(**_sentry_options())

# Celery Configuration
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 30 * 60
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_WORKER_LOG_FORMAT = '[%(asctime)s: %(levelname)s/%(processName)s] %(message)s'
CELERY_WORKER_TASK_LOG_FORMAT = '[%(asctime)s: %(levelname)s/%(processName)s][%(task_name)s(%(task_id)s)] %(message)s'
CELERY_BROKER_POOL_LIMIT = 3
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_CONNECTION_TIMEOUT = 2
CELERY_BROKER_TRANSPORT_OPTIONS = {'socket_connect_timeout': 2, 'socket_timeout': 2}
CELERY_TASK_PUBLISH_RETRY = False
CELERY_TASK_IGNORE_RESULT = False
CELERY_RESULT_EXPIRES = 60 * 60
CELERY_TASK_ALWAYS_EAGER = 'test' in sys.argv or 'behave' in sys.argv

CELERY_BEAT_SCHEDULE = {
    'refresh-forecasts': {
        'task': 'backoffice.tasks.refresh_forecasts',
        'schedule': crontab(minute=42),
    },
    'deliver-event-notifications': {
        'task': 'backoffice.tasks.deliver_event_notifications',
        'schedule': crontab(minute='*/5'),
    },
}


def _rate_limits_cache() -> dict:
    if 'test' in sys.argv or 'behave' in sys.argv:
        return {'BACKEND': 'django.core.cache.backends.dummy.DummyCache'}

    if not os.environ.get('REDIS_URL'):
        return {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'rate_limits',
        }

    return {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': cache_redis_url(),
        'KEY_PREFIX': 'rate_limits',
        'OPTIONS': {
            'socket_connect_timeout': 1,
            'socket_timeout': 1,
            'health_check_interval': 30,
        },
    }


CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
    },
    'rate_limits': _rate_limits_cache(),
}

REGISTRATION_ALERT_EMAILS = [
    e.strip() for e in os.environ.get('REGISTRATION_ALERT_EMAILS', '').split(',') if e.strip()
]

# Django-allauth Configuration
ACCOUNT_LOGIN_METHODS = {'email'}
ACCOUNT_SIGNUP_FIELDS = ['email*']
ACCOUNT_EMAIL_VERIFICATION = 'none'
SOCIALACCOUNT_AUTO_SIGNUP = True
SOCIALACCOUNT_EMAIL_AUTHENTICATION = True
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = True
SOCIALACCOUNT_LOGIN_ON_GET = True
SOCIALACCOUNT_ADAPTER = 'backoffice.adapters.RideHubSocialAccountAdapter'

SOCIALACCOUNT_PROVIDERS = {
    'microsoft': {
        'TENANT': os.environ.get('AZURE_AD_TENANT_ID', ''),
        'VERIFIED_EMAIL': True,
        'APP': {
            'client_id': os.environ.get('AZURE_AD_CLIENT_ID', ''),
            'secret': os.environ.get('AZURE_AD_CLIENT_SECRET', ''),
        },
    }
}

AZURE_AD_STAFF_DOMAIN = '@ottawabicycleclub.ca'

if 'test' in sys.argv:
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']