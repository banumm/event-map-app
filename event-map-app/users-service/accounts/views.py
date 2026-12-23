import json
import logging
import os
import re
import socket

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .auth import create_access_token, require_auth, require_role
from .errors import ApiError
from . import store
from .ratelimit import rate_limit

logger = logging.getLogger("users-service")

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,150}$")
ROLE_USER, ROLE_ORGANIZER, ROLE_ADMIN = "user", "organizer", "admin"
PUBLIC_ROLES = {ROLE_USER, ROLE_ORGANIZER}
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128


def _json_body(request):
    raw = request.body.decode("utf-8") if request.body else ""
    if not raw.strip():
        raise ApiError(400, "BadRequest", "Тело запроса пустое")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ApiError(
            400,
            "BadRequest",
            "Тело запроса не является корректным JSON",
            [{"field": None, "message": str(exc)}],
        ) from exc
    if not isinstance(data, dict):
        raise ApiError(
            400,
            "BadRequest",
            "Тело запроса должно быть JSON-объектом",
        )
    return data


def _iso(value):
    if value is None:
        return None
    if value.tzinfo is None:  # MongoDB возвращает наивное UTC-время
        from datetime import timezone

        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _user_payload(user):
    """Публичное представление: без password_hash и служебных полей."""
    return {
        "id": user["_id"],
        "username": user["username"],
        "email": user["email"],
        "role": user["role"],
        "created_at": _iso(user["created_at"]),
    }


def _validate_registration(data):
    details = []

    username = data.get("username")
    if not isinstance(username, str) or not username.strip():
        details.append({"field": "username", "message": "логин обязателен"})
    elif not USERNAME_RE.match(username.strip()):
        details.append({
            "field": "username",
            "message": "логин: 3-150 символов, латиница, цифры, '_', '.', '-'",
        })

    email = data.get("email")
    if not isinstance(email, str) or not email.strip():
        details.append({"field": "email", "message": "email обязателен"})
    else:
        try:
            validate_email(email.strip())
        except DjangoValidationError:
            details.append({"field": "email", "message": "некорректный формат email"})

    password = data.get("password")
    if not isinstance(password, str) or not password:
        details.append({"field": "password", "message": "пароль обязателен"})
    elif len(password) < MIN_PASSWORD_LENGTH:
        details.append({
            "field": "password",
            "message": f"пароль должен содержать минимум {MIN_PASSWORD_LENGTH} символов",
        })
    elif len(password) > MAX_PASSWORD_LENGTH:
        details.append({
            "field": "password",
            "message": f"пароль не должен превышать {MAX_PASSWORD_LENGTH} символов",
        })

    role = data.get("role", ROLE_USER)
    if role not in PUBLIC_ROLES:
        details.append({
            "field": "role",
            "message": "допустимые роли при регистрации: " + ", ".join(sorted(PUBLIC_ROLES)),
        })

    return details, (username or "").strip(), (email or "").strip(), role


@require_http_methods(["GET"])
def health(request):
    """Процесс жив И база данных отвечает; иначе 503 (ПР7)."""
    ok, error = store.ping()
    if ok:
        database = {"status": "ok", "backend": "mongodb"}
        status_code = 200
    else:
        database = {"status": "error", "error": error}
        status_code = 503
        logger.warning("health check failed", extra={"event": "health.fail", "dependency": "database"})
    return JsonResponse(
        {
            "status": "ok" if status_code == 200 else "unavailable",
            "service": "users-service",
            "version": os.environ.get("APP_VERSION", "6.0.0"),
            "instance": socket.gethostname(),
            "checks": {"database": database},
        },
        status=status_code,
    )


@csrf_exempt
@require_http_methods(["POST"])
@rate_limit("register")
def register(request):
    """Регистрация пользователя. Пароль сразу сохраняется только в виде хэша."""
    data = _json_body(request)
    details, username, email, role = _validate_registration(data)
    if details:
        raise ApiError(400, "ValidationError", "Ошибка валидации", details)

    duplicates = []
    if store.username_taken(username):
        duplicates.append({"field": "username", "message": "логин уже занят"})
    if store.email_taken(email):
        duplicates.append({"field": "email", "message": "email уже зарегистрирован"})
    if duplicates:
        raise ApiError(
            409,
            "Conflict",
            "Пользователь с таким логином или email уже существует",
            duplicates,
        )

    try:
        # Пароль сразу превращается в хэш Argon2 (PASSWORD_HASHERS в settings).
        user = store.create(username, email, make_password(data["password"]), role)
    except store.DuplicateKeyError as exc:  # гонка: уникальный индекс MongoDB
        raise ApiError(
            409,
            "Conflict",
            "Пользователь с таким логином или email уже существует",
        ) from exc

    return JsonResponse(_user_payload(user), status=201)


@csrf_exempt
@require_http_methods(["POST"])
@rate_limit("login")
def login_view(request):
    """Проверяет логин/пароль (username или email) и выдаёт JWT."""
    data = _json_body(request)
    identifier = data.get("username") or data.get("email") or data.get("login")
    password = data.get("password")

    if not isinstance(identifier, str) or not identifier.strip() or not password:
        raise ApiError(
            400,
            "ValidationError",
            "Ошибка валидации",
            [{"field": "username", "message": "укажите username/email и password"}],
        )

    identifier = identifier.strip()
    user = store.find_by_login(identifier)

    if (user is None or not isinstance(password, str)
            or not check_password(password, user["password_hash"]) or not user["is_active"]):
        raise ApiError(
            401,
            "InvalidCredentials",
            "Неверный логин или пароль",
        )

    store.touch_last_login(user["_id"])
    token = create_access_token(user)
    return JsonResponse({
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": settings.JWT_EXPIRES_MINUTES * 60,
        "user": _user_payload(user),
    })


@require_http_methods(["GET"])
@require_auth
def me(request):
    return JsonResponse(_user_payload(request.auth_user))


@require_http_methods(["GET"])
@require_auth
@require_role(ROLE_ADMIN)
def list_users(request):
    users = [_user_payload(user) for user in store.list_all()]
    return JsonResponse({"items": users, "total": len(users)})


@require_http_methods(["GET"])
def get_user(request, user_id):
    """
    Внутренний эндпоинт для других сервисов: существование и роль пользователя.
    Наружу users-service не публикуется (см. архитектуру в README).
    """
    user = store.get(user_id)
    if user is None:
        raise ApiError(
            404,
            "NotFound",
            "Пользователь не найден",
            [{"field": "id", "message": f"пользователь {user_id} не найден"}],
        )
    return JsonResponse(_user_payload(user))
