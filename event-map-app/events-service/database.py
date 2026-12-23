"""
Подключение к MongoDB и подготовка схемы (база events_db).

Строка подключения задаётся ТОЛЬКО через переменные окружения
(см. .env.example и k8s/):
    MONGO_URL=mongodb://user:password@mongo:27017/?authSource=admin
    MONGO_DB=events_db
    MONGO_URL=mongomock://   — база в памяти процесса (только для тестов)

Коллекции:
    categories    — справочник категорий;
    events        — мероприятия (категория встроена в документ);
    cache_state   — служебный счётчик поколений кэша для нескольких реплик.

MongoDB — документная СБД без фиксированной схемы, поэтому структура
документов дополнительно закреплена валидатором $jsonSchema на стороне
самой базы: некорректный документ отклоняется, даже если обойти API.
ensure_schema() идемпотентна и выполняется при каждом старте контейнера
(docker-entrypoint.sh → python init_db.py) — это аналог миграций.
"""

import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from pymongo import ASCENDING, DESCENDING, MongoClient

from observability import metrics

load_dotenv()

MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB = os.environ.get("MONGO_DB", "events_db")
MONGO_TIMEOUT_MS = int(os.environ.get("MONGO_TIMEOUT_MS", "3000"))

CATEGORY_SCHEMA = {
    "bsonType": "object",
    "required": ["_id", "name", "slug", "created_at"],
    "properties": {
        "_id": {"bsonType": "string"},
        "name": {"bsonType": "string", "minLength": 1, "maxLength": 50},
        "slug": {"bsonType": "string", "minLength": 1, "maxLength": 50},
        "created_at": {"bsonType": "date"},
    },
}

EVENT_SCHEMA = {
    "bsonType": "object",
    "required": ["_id", "title", "description", "location", "starts_at",
                 "category", "organizer_id", "created_at", "updated_at"],
    "properties": {
        "_id": {"bsonType": "string"},
        "title": {"bsonType": "string", "minLength": 2, "maxLength": 100},
        "description": {"bsonType": "string", "minLength": 1, "maxLength": 2000},
        # GeoJSON-точка: [долгота, широта] — формат 2dsphere-индекса MongoDB.
        "location": {
            "bsonType": "object",
            "required": ["type", "coordinates"],
            "properties": {
                "type": {"enum": ["Point"]},
                "coordinates": {
                    "bsonType": "array", "minItems": 2, "maxItems": 2,
                    "items": [
                        {"bsonType": "double", "minimum": -180, "maximum": 180},
                        {"bsonType": "double", "minimum": -90, "maximum": 90},
                    ],
                },
            },
        },
        "starts_at": {"bsonType": "date"},
        "category": {
            "bsonType": "object",
            "required": ["id", "name"],
            "properties": {"id": {"bsonType": "string"}, "name": {"bsonType": "string"}},
        },
        "organizer_id": {"bsonType": "string", "minLength": 1, "maxLength": 64},
        "created_at": {"bsonType": "date"},
        "updated_at": {"bsonType": "date"},
    },
}

_client = None


def get_client():
    global _client
    if _client is None:
        if MONGO_URL.startswith("mongomock://"):
            import mongomock

            _client = mongomock.MongoClient(tz_aware=False)
        else:
            # Явные тайм-ауты: при остановленной БД запросы и /health не зависают.
            _client = MongoClient(
                MONGO_URL,
                serverSelectionTimeoutMS=MONGO_TIMEOUT_MS,
                connectTimeoutMS=MONGO_TIMEOUT_MS,
                socketTimeoutMS=MONGO_TIMEOUT_MS * 3,
            )
    return _client


def get_db():
    return get_client()[MONGO_DB]


def collection(name):
    return get_db()[name]


def count_query():
    """Метрика db_queries_total: доказывает, что попадание в кэш не идёт в БД."""
    metrics.inc("db_queries_total", help_text="Запросы к MongoDB")


def _apply_validator(db, name, schema):
    options = {"validator": {"$jsonSchema": schema}, "validationLevel": "strict"}
    if name not in db.list_collection_names():
        try:
            db.create_collection(name, **options)
        except (NotImplementedError, TypeError):  # mongomock: валидаторов нет
            db.create_collection(name)
    else:
        try:
            db.command("collMod", name, **options)
        except (NotImplementedError, TypeError):
            pass


def ensure_schema():
    """Коллекции, валидаторы и индексы. Повторный вызов ничего не ломает."""
    db = get_db()
    _apply_validator(db, "categories", CATEGORY_SCHEMA)
    _apply_validator(db, "events", EVENT_SCHEMA)

    db.categories.create_index([("name", ASCENDING)], unique=True, name="uq_category_name")
    db.categories.create_index([("slug", ASCENDING)], unique=True, name="uq_category_slug")

    events = db.events
    # Список по умолчанию отсортирован по дате начала; фильтр по категории + дата.
    events.create_index([("starts_at", ASCENDING), ("_id", ASCENDING)], name="ix_starts_at")
    events.create_index([("category.name", ASCENDING), ("starts_at", ASCENDING)],
                        name="ix_category_starts_at")
    events.create_index([("organizer_id", ASCENDING)], name="ix_organizer")
    events.create_index([("created_at", DESCENDING)], name="ix_created_at")
    try:
        events.create_index([("location", "2dsphere")], name="ix_location_geo")
    except (NotImplementedError, TypeError, ValueError):  # mongomock
        pass


def utcnow():
    """Наивное UTC-время: MongoDB хранит даты в UTC с точностью до миллисекунд."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def to_iso(dt):
    """Сериализация datetime в ISO 8601 с суффиксом +00:00 (формат API из ПР2)."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="seconds")


def from_iso(value):
    """Парсинг ISO 8601 (с Z/+00:00) в наивное UTC-время БД."""
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def connect_and_log():
    """Проверяет соединение при старте (требование ПР3)."""
    get_db().command("ping")
    host = "mongomock" if MONGO_URL.startswith("mongomock://") else MONGO_URL.rsplit("@", 1)[-1]
    return "mongodb", f"mongodb://{host.removeprefix('mongodb://')} db={MONGO_DB}"


def check_database():
    """Проверка доступности БД для /health: (ok, текст ошибки или None)."""
    try:
        get_db().command("ping")
        return True, None
    except Exception as exc:  # noqa: BLE001 — /health не должен падать
        return False, (str(exc).splitlines() or [type(exc).__name__])[0][:200]
