"""
Хранилище пользователей в MongoDB (коллекция users базы users_db).

Единственный модуль users-service, который знает, как пользователи хранятся
в базе: представления (views.py) и аутентификация (auth.py) вызывают только
функции этого модуля.

Документ пользователя:
    {
      "_id": "uuid4-строка",
      "username": "alice",        "username_lower": "alice",
      "email": "a@example.com",   "email_lower": "a@example.com",
      "password_hash": "argon2$...",          # сам пароль не хранится
      "role": "user" | "organizer" | "admin",
      "is_active": true,
      "created_at": ISODate, "last_login": ISODate | null
    }

Поля *_lower нужны для уникальности логина и email без учёта регистра:
на них построены уникальные индексы. Схему документа дополнительно
проверяет сама MongoDB (валидатор $jsonSchema, см. ensure_schema).
"""

import uuid
from datetime import datetime, timezone

from django.conf import settings
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError  # noqa: F401 — реэкспорт

ROLES = ("user", "organizer", "admin")

USER_SCHEMA = {
    "bsonType": "object",
    "required": ["_id", "username", "username_lower", "email", "email_lower",
                 "password_hash", "role", "is_active", "created_at"],
    "properties": {
        "_id": {"bsonType": "string"},
        "username": {"bsonType": "string", "minLength": 3, "maxLength": 150},
        "username_lower": {"bsonType": "string"},
        "email": {"bsonType": "string", "maxLength": 254},
        "email_lower": {"bsonType": "string"},
        # Хранится только хэш: строка обязана начинаться с названия алгоритма.
        "password_hash": {"bsonType": "string", "pattern": "^(argon2|pbkdf2_sha256)\\$"},
        "role": {"enum": list(ROLES)},
        "is_active": {"bsonType": "bool"},
        "created_at": {"bsonType": "date"},
        "last_login": {"bsonType": ["date", "null"]},
    },
}

_client = None


def get_client():
    """Ленивое подключение. MONGO_URL=mongomock:// — база в памяти (тесты)."""
    global _client
    if _client is None:
        url = settings.MONGO_URL
        if url.startswith("mongomock://"):
            import mongomock

            _client = mongomock.MongoClient()
        else:
            timeout = settings.MONGO_TIMEOUT_MS
            # Явные тайм-ауты: при остановленной БД запросы и /health не зависают.
            _client = MongoClient(url, serverSelectionTimeoutMS=timeout,
                                  connectTimeoutMS=timeout, socketTimeoutMS=timeout * 3)
    return _client


def get_db():
    return get_client()[settings.MONGO_DB]


def users():
    return get_db()["users"]


def ping():
    """Проверка доступности БД для /health: (ok, текст ошибки или None)."""
    try:
        get_db().command("ping")
        return True, None
    except Exception as exc:  # noqa: BLE001 — /health не должен падать
        return False, (str(exc).splitlines() or [type(exc).__name__])[0][:200]


def ensure_schema():
    """Создаёт коллекцию с валидатором и индексы. Идемпотентно (аналог миграции)."""
    db = get_db()
    if "users" not in db.list_collection_names():
        try:
            db.create_collection("users", validator={"$jsonSchema": USER_SCHEMA},
                                 validationLevel="strict")
        except (NotImplementedError, TypeError):  # mongomock не поддерживает валидаторы
            db.create_collection("users")
    else:
        try:
            db.command("collMod", "users", validator={"$jsonSchema": USER_SCHEMA},
                       validationLevel="strict")
        except (NotImplementedError, TypeError):
            pass
    coll = db["users"]
    coll.create_index([("username_lower", ASCENDING)], unique=True, name="uq_username")
    coll.create_index([("email_lower", ASCENDING)], unique=True, name="uq_email")
    coll.create_index([("created_at", DESCENDING)], name="ix_created_at")


def _now():
    return datetime.now(timezone.utc)


def get(user_id):
    if not isinstance(user_id, str) or not user_id:
        return None
    return users().find_one({"_id": user_id})


def find_by_login(identifier):
    """Пользователь по логину ИЛИ email без учёта регистра."""
    value = identifier.strip().lower()
    return users().find_one({"$or": [{"username_lower": value}, {"email_lower": value}]})


def username_taken(username):
    return users().count_documents({"username_lower": username.lower()}, limit=1) > 0


def email_taken(email):
    return users().count_documents({"email_lower": email.lower()}, limit=1) > 0


def create(username, email, password_hash, role="user"):
    """Вставляет пользователя. При гонке дубликатов MongoDB бросит DuplicateKeyError."""
    doc = {
        "_id": str(uuid.uuid4()),
        "username": username,
        "username_lower": username.lower(),
        "email": email,
        "email_lower": email.lower(),
        "password_hash": password_hash,
        "role": role,
        "is_active": True,
        "created_at": _now(),
        "last_login": None,
    }
    users().insert_one(doc)
    return doc


def list_all():
    return list(users().find({}, sort=[("created_at", DESCENDING), ("_id", ASCENDING)]))


def touch_last_login(user_id):
    users().update_one({"_id": user_id}, {"$set": {"last_login": _now()}})
