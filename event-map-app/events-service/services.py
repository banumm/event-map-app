"""
Слой бизнес-логики (services).

Правила предметной области, валидация, сборка ответа. Данными управляет
слой доступа (repository/, MongoDB). Маршруты вызывают только методы
EventsService.
"""

import logging
import os
import threading
import time
import uuid
from functools import wraps

from pymongo.errors import ConnectionFailure

from cache import HIT, LIST_PREFIX, STALE, event_key, events_cache, list_key
from database import collection, from_iso, to_iso, utcnow
from errors import ApiError
from observability import metrics
from repository.categories import CategoryRepository
from repository.events import EventRepository
from validation import CATEGORIES, validate_event, validate_query_params

logger = logging.getLogger("events-service.service")

# Ошибки уровня соединения с БД (база остановлена, сеть, тайм-аут выбора сервера).
DB_UNAVAILABLE_ERRORS = (ConnectionFailure,)


class EventNotFoundError(ApiError):
    def __init__(self, event_id):
        super().__init__(
            404,
            "NotFound",
            "Мероприятие не найдено",
            [{"field": "id", "message": f"событие {event_id} не найдено"}],
        )


class ValidationFailedError(ApiError):
    def __init__(self, details):
        super().__init__(400, "ValidationError", "Ошибка валидации", details)


class DatabaseUnavailableError(ApiError):
    def __init__(self):
        super().__init__(
            503,
            "ServiceUnavailable",
            "База данных временно недоступна, повторите запрос позже",
            [{"field": None, "message": "database unavailable"}],
        )


def _guard_db(operation):
    """Переводит сбой соединения с БД в контролируемый ответ 503 и пишет лог."""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except DB_UNAVAILABLE_ERRORS as exc:
                logger.error(
                    "database unavailable",
                    extra={"event": "db.unavailable", "operation": operation,
                           "error": str(exc)[:300]},
                )
                raise DatabaseUnavailableError() from exc
        return wrapper
    return decorator


# ---- Согласование кэша между репликами (Kubernetes) ----
#
# Кэш живёт в памяти процесса. Когда events-service масштабирован до
# нескольких подов, запись в одном поде должна сбросить кэш и в остальных.
# Для этого в MongoDB хранится счётчик «поколения» кэша (cache_state):
# каждая запись увеличивает его, а каждый под не чаще раза в
# EVENTS_CACHE_SYNC_SECONDS сверяет своё поколение с базой и при
# расхождении очищает локальный кэш. Задержка согласования — не больше
# этого интервала; попадание в кэш по-прежнему не обращается к events.

CACHE_SYNC_SECONDS = float(os.environ.get("EVENTS_CACHE_SYNC_SECONDS", "2"))
_GENERATION_ID = "events"
_sync_lock = threading.Lock()
_sync_state = {"generation": None, "checked_at": float("-inf")}


def _read_generation():
    doc = collection("cache_state").find_one({"_id": _GENERATION_ID})
    return (doc or {}).get("generation", 0)


def sync_cache_with_replicas(clock=time.monotonic):
    now = clock()
    with _sync_lock:
        if now - _sync_state["checked_at"] < CACHE_SYNC_SECONDS:
            return
        _sync_state["checked_at"] = now
    try:
        generation = _read_generation()
    except ConnectionFailure:
        return  # БД недоступна: кэш остаётся, сработает stale-on-error
    metrics.inc("cache_sync_checks_total", help_text="Сверки поколения кэша с MongoDB")
    with _sync_lock:
        previous = _sync_state["generation"]
        _sync_state["generation"] = generation
    if previous is not None and generation != previous:
        events_cache.clear()
        logger.info("cache cleared by another replica",
                    extra={"event": "cache.sync_clear", "generation": generation})


def reset_cache_sync():
    with _sync_lock:
        _sync_state.update(generation=None, checked_at=float("-inf"))


def _invalidate_after_write(event_id, reason):
    """Инвалидация после успешной записи: все списки + карточка события,
    затем сигнал остальным репликам через счётчик поколения в MongoDB."""
    events_cache.invalidate(event_key(event_id), prefix=LIST_PREFIX, reason=reason)
    try:
        doc = collection("cache_state").find_one_and_update(
            {"_id": _GENERATION_ID}, {"$inc": {"generation": 1}},
            upsert=True, return_document=True,
        )
        with _sync_lock:
            _sync_state["generation"] = (doc or {}).get("generation")
    except ConnectionFailure:
        logger.warning("cache generation not published",
                       extra={"event": "cache.sync_failed", "reason": reason})


class ForbiddenError(ApiError):
    def __init__(self, message="Недостаточно прав для выполнения операции"):
        super().__init__(
            403,
            "Forbidden",
            message,
            [{"field": "organizer_id", "message": message}],
        )


def _is_admin(actor):
    return actor.get("role") == "admin"


def _authorize_event(event, actor):
    if _is_admin(actor):
        return
    if event["organizer_id"] != str(actor.get("sub")):
        raise ForbiddenError("Изменять мероприятие может только владелец или администратор")


def _serialize(event):
    """Документ MongoDB → представление API (формат не изменился с ПР2)."""
    lng, lat = event["location"]["coordinates"]
    return {
        "id": event["_id"],
        "title": event["title"],
        "description": event["description"],
        "lat": lat,
        "lng": lng,
        "starts_at": to_iso(event["starts_at"]),
        "category": event["category"]["name"],
        "organizer_id": event["organizer_id"],
        "created_at": to_iso(event["created_at"]),
        "updated_at": to_iso(event["updated_at"]),
    }


def _location(lat, lng):
    return {"type": "Point", "coordinates": [float(lng), float(lat)]}


def _category_ref(name):
    category = CategoryRepository().get_or_create(name)
    return {"id": category["_id"], "name": category["name"]}


class EventsService:
    # ---- список с пагинацией и фильтрами (кэшируется, ПР6) ----
    def list(self, page, limit, category=None, date_from=None, date_to=None, sort=None):
        """Возвращает (результат, статус кэша: HIT / MISS / STALE / BYPASS)."""
        details = validate_query_params(
            page=page, limit=limit, category=category,
            date_from=date_from, date_to=date_to, sort=sort,
        )
        if details:
            raise ValidationFailedError(details)

        sort = sort or "starts_at"
        page = int(page) if page is not None else 1
        limit = int(limit) if limit is not None else 20

        sync_cache_with_replicas()
        key = list_key(page, limit, category, date_from, date_to, sort)
        status, cached = events_cache.get(key)
        if status == HIT:
            return cached, status

        try:
            result = self._list_from_db(page, limit, category, date_from, date_to, sort)
        except DatabaseUnavailableError:
            stale = events_cache.get_stale(key)
            if stale is not None:
                logger.warning("serving stale cache", extra={"event": "cache.stale", "key": key})
                return stale, STALE
            raise
        events_cache.set(key, result)
        return result, status

    @_guard_db("events.list")
    def _list_from_db(self, page, limit, category, date_from, date_to, sort="starts_at"):
        events_repo = EventRepository()
        # Фильтр по встроенному в документ имени категории: если такой
        # категории нет ни у одного события, список просто пуст.
        query = events_repo.build_filter(
            category=category, date_from=from_iso(date_from), date_to=from_iso(date_to),
        )
        total = events_repo.count(query)
        rows = events_repo.page(query, limit, (page - 1) * limit, sort)
        items = [_serialize(e) for e in rows]
        logger.info("events loaded from database",
                    extra={"event": "db.query", "operation": "events.list", "rows": len(items)})
        return {"items": items, "total": total, "page": page, "limit": limit}

    # ---- получение одной записи (кэшируется, ПР6) ----
    def get(self, event_id):
        """Возвращает (событие, статус кэша)."""
        sync_cache_with_replicas()
        key = event_key(event_id)
        status, cached = events_cache.get(key)
        if status == HIT:
            return cached, status
        try:
            result = self._get_from_db(event_id)
        except DatabaseUnavailableError:
            stale = events_cache.get_stale(key)
            if stale is not None:
                logger.warning("serving stale cache", extra={"event": "cache.stale", "key": key})
                return stale, STALE
            raise
        events_cache.set(key, result)
        return result, status

    @_guard_db("events.get")
    def _get_from_db(self, event_id):
        event = EventRepository().get(event_id)
        if event is None:
            raise EventNotFoundError(event_id)
        return _serialize(event)

    # ---- создание ----
    @_guard_db("events.create")
    def create(self, payload, actor):
        details = validate_event(payload)
        if details:
            raise ValidationFailedError(details)

        if _is_admin(actor):
            organizer_id = (payload.get("organizer_id") or "").strip() or str(actor["sub"])
        else:
            organizer_id = str(actor["sub"])

        now = utcnow()
        event = {
            "_id": str(uuid.uuid4()),
            "title": payload["title"].strip(),
            "description": payload["description"].strip(),
            "location": _location(payload["lat"], payload["lng"]),
            "starts_at": from_iso(payload["starts_at"]),
            "category": _category_ref(payload["category"]),
            "organizer_id": organizer_id,
            "created_at": now,
            "updated_at": now,
        }
        EventRepository().add(event)
        result = _serialize(event)
        _invalidate_after_write(result["id"], "event created")
        return result

    # ---- полное обновление (PUT) ----
    @_guard_db("events.replace")
    def replace(self, event_id, payload, actor):
        repo = EventRepository()
        event = repo.get(event_id)
        if event is None:
            raise EventNotFoundError(event_id)
        _authorize_event(event, actor)

        details = validate_event(payload)
        if details:
            raise ValidationFailedError(details)

        if _is_admin(actor):
            organizer_id = (payload.get("organizer_id") or "").strip() or event["organizer_id"]
        else:
            organizer_id = str(actor["sub"])

        updated = repo.update(event_id, {
            "title": payload["title"].strip(),
            "description": payload["description"].strip(),
            "location": _location(payload["lat"], payload["lng"]),
            "starts_at": from_iso(payload["starts_at"]),
            "category": _category_ref(payload["category"]),
            "organizer_id": organizer_id,
            "updated_at": utcnow(),
        })
        if updated is None:  # удалено параллельным запросом
            raise EventNotFoundError(event_id)
        result = _serialize(updated)
        _invalidate_after_write(event_id, "event replaced")
        return result

    # ---- частичное обновление (PATCH) ----
    @_guard_db("events.patch")
    def patch(self, event_id, patch, actor):
        repo = EventRepository()
        event = repo.get(event_id)
        if event is None:
            raise EventNotFoundError(event_id)
        _authorize_event(event, actor)

        details = validate_event(patch, partial=True)
        if details:
            raise ValidationFailedError(details)

        lng, lat = event["location"]["coordinates"]
        fields = {}
        for field, value in patch.items():
            if field == "category":
                fields["category"] = _category_ref(value)
            elif field == "organizer_id":
                if _is_admin(actor):
                    fields["organizer_id"] = value.strip()
            elif field == "lat":
                lat = value
            elif field == "lng":
                lng = value
            elif field == "starts_at":
                fields["starts_at"] = from_iso(value)
            elif field in ("title", "description"):
                fields[field] = value.strip()
            # id, created_at, updated_at клиент изменить не может.
        if "lat" in patch or "lng" in patch:
            fields["location"] = _location(lat, lng)
        fields["updated_at"] = utcnow()
        updated = repo.update(event_id, fields)
        if updated is None:
            raise EventNotFoundError(event_id)
        result = _serialize(updated)
        _invalidate_after_write(event_id, "event updated")
        return result

    # ---- удаление ----
    @_guard_db("events.delete")
    def delete(self, event_id, actor):
        repo = EventRepository()
        event = repo.get(event_id)
        if event is None:
            raise EventNotFoundError(event_id)
        _authorize_event(event, actor)
        repo.remove(event_id)
        _invalidate_after_write(event_id, "event deleted")


def seed_categories():
    """Начальное наполнение справочника категорий (вызывается при старте)."""
    repo = CategoryRepository()
    for name in sorted(CATEGORIES):
        repo.get_or_create(name)
