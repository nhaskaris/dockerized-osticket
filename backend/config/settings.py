import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ImproperlyConfigured(f"The environment variable {name} must be set.")
    return value


DEBUG = env_bool("DJANGO_DEBUG", False)
SECRET_KEY = required("DJANGO_SECRET_KEY")
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "rest_framework",
    "core",
    "osticket",
    "api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "api.security.AccessListMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "api.plugin_activity.ActivityMiddleware",
    "api.i18n.current.LanguageMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": required("DB_NAME"),
        "USER": required("DB_USER"),
        "PASSWORD": required("DB_PASSWORD"),
        "HOST": os.environ.get("DB_HOST", "db"),
        "PORT": os.environ.get("DB_PORT", "3306"),
        "CONN_MAX_AGE": 60,
        "OPTIONS": {
            "charset": "utf8mb4",
            "init_command": "SET sql_mode='STRICT_ALL_TABLES'",
        },
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
# ost-config.php, mounted read-only, is where SECRET_SALT is read from (mail passwords and Message-IDs)
OST_CONFIG_FILE = os.environ.get("OST_CONFIG_FILE", "/var/osticket-config/ost-config.php")
OST_SECRET_SALT = os.environ.get("OST_SECRET_SALT", "")  # overrides the file
OST_MAIL_ENABLED = env_bool("OST_MAIL_ENABLED", True)
OST_PLUGINS_ENABLED = env_bool("OST_PLUGINS_ENABLED", True)  # 0 starts the help desk with every plugin off
OST_PLUGINS_DIR = os.environ.get("OST_PLUGINS_DIR", "/plugins")
# Two-factor authentication is mandatory for agents; BACKEND_REQUIRE_2FA=0 leaves it to the admin setting
REQUIRE_AGENT_2FA = env_bool("BACKEND_REQUIRE_2FA", True)
OST_SMTP_VERIFY_CERT = env_bool("OST_SMTP_VERIFY_CERT", True)
# the languages (backend/locale), a folder with a site's own on top of them, and the list of
# texts the React code uses (empty: every text)
OST_LOCALE_DIR = str(BASE_DIR / "locale")
OST_EXTRA_LOCALE_DIR = os.environ.get("OST_EXTRA_LOCALE_DIR", "")
OST_STRINGS_FILE = os.environ.get("OST_STRINGS_FILE", "")
# the site's /images/ folder, shared with the web container (Asset Manager); empty = not available
OST_ASSETS_DIR = os.environ.get("OST_ASSETS_DIR", "")
# the built screens (client.html for the old portal addresses) and the images shipped with the code
OST_APP_DIR = os.environ.get("OST_APP_DIR", str(BASE_DIR.parent / "osTicket/upload/scp/app"))
OST_IMAGES_DIR = str(BASE_DIR.parent / "osTicket/upload/images")
OST_VERSION_FILE = os.environ.get("OST_VERSION_FILE", "/fork-version.txt")
OST_TABLE_PREFIX = os.environ.get("OST_TABLE_PREFIX", "ost_")
_root = os.environ.get("OST_ROOT_PATH", "").strip("/")
OST_ROOT_PATH = f"/{_root}/" if _root else "/"  # where osTicket is served: "/" or "/support/"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "api.plugins.PasswordCheck"},
]
# Agent passwords are written as Argon2id (api/passwords.py) once this is on. The PHP panel must then be the
# version that reads Argon2 (it is, in this repository), so docker-compose.backend.yml turns it on and the
# code itself defaults to off.
ARGON2_PASSWORDS = env_bool("OST_ARGON2_PASSWORDS", False)
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",  # accepted so older hashes can be upgraded on login
]

LANGUAGE_CODE = "en"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
SESSION_COOKIE_NAME = "ost_api_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 8  # idle time: every response renews the cookie ...
SESSION_SAVE_EVERY_REQUEST = True
SESSION_ABSOLUTE_SECONDS = 60 * 60 * 24  # ... but nobody stays signed in longer than this
CSRF_COOKIE_SAMESITE = "Lax"
# TLS is ended by a reverse proxy in front (the Docker site speaks plain HTTP):
# trust its forwarded-protocol header only when asked.
BEHIND_PROXY = env_bool("DJANGO_BEHIND_PROXY", False)
PROXY_HOPS = int(os.environ.get("DJANGO_PROXY_HOPS", "1"))  # proxies in a row that append to X-Forwarded-For
if BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

SECURE_SSL_REDIRECT = env_bool("DJANGO_SSL_REDIRECT", not DEBUG)
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_HSTS_SECONDS = 0 if DEBUG else int(os.environ.get("DJANGO_HSTS_SECONDS", "31536000"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# Browser preload lists cannot be undone, so that is a deliberate later decision, not a default
SILENCED_SYSTEM_CHECKS = ["security.W021"]
# The health checks are called over plain HTTP by Docker and the proxy
SECURE_REDIRECT_EXEMPT = [r"^healthz$", r"^readyz$"]

REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": ["api.auth.SignedIn"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {"anon": "60/min", "user": "600/min"},
    "NUM_PROXIES": PROXY_HOPS if BEHIND_PROXY else 0,
    "EXCEPTION_HANDLER": "api.problems.exception_handler",
    "DEFAULT_AUTHENTICATION_CLASSES": ["api.auth.StaffSessionAuthentication"],
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
        "database_errors": {"class": "api.errorlog.DatabaseErrorHandler", "level": "ERROR"},
    },
    "root": {"handlers": ["console", "database_errors"], "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO")},
}
