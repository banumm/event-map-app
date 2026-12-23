"""
Users Service — конфигурация Django.

Зона ответственности: регистрация, логин, профиль, роли (user / organizer / admin),
выдача JWT. Владеет данными: коллекция users в MongoDB (база users_db).

Пароли хранятся только в виде хэша Argon2 (PASSWORD_HASHERS).
JWT подписывается общим секретом JWT_SECRET: тот же секрет проверяют
events-service и attendance-service.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


def _env_bool(name, default="0"):
    return os.environ.get(name, default).lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-secret-key-change-me")

DEBUG = _env_bool("DJANGO_DEBUG", "0")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",")
    if host.strip()
]

# ORM Django не используется: данные хранятся в MongoDB (accounts/store.py).
INSTALLED_APPS = [
    "accounts",
]

MIDDLEWARE = [
    # Первым: видит итоговый статус ответа, в т.ч. сформированный обработчиком ошибок.
    "accounts.observability.ObservabilityMiddleware",
    "accounts.middleware.UnifiedErrorMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"

WSGI_APPLICATION = "config.wsgi.application"

# MongoDB (ПР3 → экзамен): своя база users_db в общем кластере MongoDB.
#   MONGO_URL=mongodb://user:password@host:27017/?authSource=admin
#   MONGO_URL=mongomock://   — база в памяти процесса (только для тестов)
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB = os.environ.get("MONGO_DB", "users_db")
MONGO_TIMEOUT_MS = int(os.environ.get("MONGO_TIMEOUT_MS", "3000"))

# Реляционная БД Django не нужна: ORM не используется.
DATABASES = {}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
]

JWT_SECRET = os.environ.get("JWT_SECRET", "dev-jwt-secret-change-me")
JWT_ALGORITHM = os.environ.get("JWT_ALGORITHM", "HS256")
JWT_ISSUER = os.environ.get("JWT_ISSUER", "event-map-users-service")
JWT_EXPIRES_MINUTES = int(os.environ.get("JWT_EXPIRES_MINUTES", "60"))

# Ограничение частоты запросов на /auth/login и /auth/register.
AUTH_RATE_LIMIT = int(os.environ.get("AUTH_RATE_LIMIT", "10"))
AUTH_RATE_WINDOW_SECONDS = int(os.environ.get("AUTH_RATE_WINDOW_SECONDS", "60"))

LANGUAGE_CODE = "ru"
TIME_ZONE = "Asia/Almaty"
USE_I18N = True
USE_TZ = True


# Структурированные логи в stdout (ПР7): одна JSON-строка на событие.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "accounts.observability.JsonFormatter"}},
    "handlers": {"stdout": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["stdout"], "level": os.environ.get("LOG_LEVEL", "INFO")},
    "loggers": {
        # access-лог пишет ObservabilityMiddleware; стандартный django.server/request
        # оставляем только для предупреждений и ошибок.
        "django.server": {"level": "WARNING"},
        "django.request": {"level": "ERROR"},
    },
}
