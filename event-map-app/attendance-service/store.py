"""
Хранилище отметок участия в MongoDB (коллекция attendance базы attendance_db).

До экзамена отметки хранились в словаре в памяти процесса и пропадали при
перезапуске; теперь они живут в БД, поэтому сервис можно перезапускать и
масштабировать на несколько подов Kubernetes.

Документ:
    {"_id": uuid, "event_id": str, "user_id": str,
     "status": "going" | "interested" | "cancelled",
     "created_at": ISODate, "updated_at": ISODate}

Уникальный индекс (event_id, user_id): один пользователь имеет одну отметку
на мероприятие; повторная отметка меняет статус (upsert), а не дублирует запись.
"""

import os
import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import ConnectionFailure  # noqa: F401 — реэкспорт для app.py

load_dotenv()

MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB = os.environ.get("MONGO_DB", "attendance_db")
MONGO_TIMEOUT_MS = int(os.environ.get("MONGO_TIMEOUT_MS", "3000"))

ATTENDANCE_SCHEMA = {
    "bsonType": "object",
    "required": ["_id", "event_id", "user_id", "status", "created_at", "updated_at"],
    "properties": {
        "_id": {"bsonType": "string"},
        "event_id": {"bsonType": "string", "minLength": 1},
        "user_id": {"bsonType": "string", "minLength": 1},
        "status": {"enum": ["going", "interested", "cancelled"]},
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

            _client = mongomock.MongoClient()
        else:
            _client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=MONGO_TIMEOUT_MS,
                                  connectTimeoutMS=MONGO_TIMEOUT_MS,
                                  socketTimeoutMS=MONGO_TIMEOUT_MS * 3)
    return _client


def reset_client(client=None):
    """Для тестов: подменить клиента (например, свежим mongomock)."""
    global _client
    _client = client


def records():
    return get_client()[MONGO_DB]["attendance"]


def ping():
    try:
        get_client()[MONGO_DB].command("ping")
        return True, None
    except Exception as exc:  # noqa: BLE001 — /health не должен падать
        return False, (str(exc).splitlines() or [type(exc).__name__])[0][:200]


def ensure_schema():
    db = get_client()[MONGO_DB]
    options = {"validator": {"$jsonSchema": ATTENDANCE_SCHEMA}, "validationLevel": "strict"}
    if "attendance" not in db.list_collection_names():
        try:
            db.create_collection("attendance", **options)
        except (NotImplementedError, TypeError):  # mongomock
            db.create_collection("attendance")
    else:
        try:
            db.command("collMod", "attendance", **options)
        except (NotImplementedError, TypeError):
            pass
    coll = db["attendance"]
    coll.create_index([("event_id", ASCENDING), ("user_id", ASCENDING)],
                      unique=True, name="uq_event_user")
    coll.create_index([("user_id", ASCENDING), ("updated_at", DESCENDING)], name="ix_user")


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _iso(dt):
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="seconds") if dt else None


def serialize(doc):
    return {
        "id": doc["_id"],
        "user_id": doc["user_id"],
        "event_id": doc["event_id"],
        "status": doc["status"],
        "created_at": _iso(doc["created_at"]),
        "updated_at": _iso(doc["updated_at"]),
    }


def upsert(event_id, user_id, status):
    """Создаёт отметку или меняет статус существующей. Возвращает (документ, создан?)."""
    now = _now()
    key = {"event_id": event_id, "user_id": user_id}
    result = records().update_one(
        key,
        {"$set": {"status": status, "updated_at": now},
         "$setOnInsert": {"_id": str(uuid.uuid4()), "created_at": now}},
        upsert=True,
    )
    return records().find_one(key), result.upserted_id is not None


def for_event(event_id):
    return list(records().find({"event_id": event_id}, sort=[("created_at", ASCENDING)]))


def counts_for_event(event_id):
    """Счётчики по статусам — агрегация на стороне MongoDB."""
    pipeline = [
        {"$match": {"event_id": event_id}},
        {"$group": {"_id": "$status", "n": {"$sum": 1}}},
    ]
    return {row["_id"]: row["n"] for row in records().aggregate(pipeline)}


def for_user(user_id):
    return list(records().find({"user_id": user_id}, sort=[("updated_at", DESCENDING)]))
