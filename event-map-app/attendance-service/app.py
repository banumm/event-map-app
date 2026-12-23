"""
Attendance Service

Зона ответственности: отметки "пойду / интересно", счётчик участников.
Владеет данными: коллекция attendance в MongoDB (база attendance_db).

Изменение данных защищено JWT (users-service). Обычный пользователь может
отмечать только себя, администратор — любого пользователя.
"""

import logging
import os
import socket

from flask import Flask, jsonify, request

import events_client
import observability
import store
from auth import current_user, require_auth
from errors import ApiError, error_response, register_error_handlers
from validation import validate_attendance_payload

SERVICE_NAME = "attendance-service"
VERSION = os.environ.get("APP_VERSION", "6.0.0")

observability.configure_logging(SERVICE_NAME, os.environ.get("LOG_LEVEL", "INFO"))
logger = logging.getLogger(SERVICE_NAME)

app = Flask(__name__)
observability.init_app(app, SERVICE_NAME)

# Коллекция и индексы готовятся при старте; если БД ещё недоступна, процесс
# не падает: /health вернёт 503, запросы — понятную ошибку 503.
try:
    store.ensure_schema()
    logger.info("database ready", extra={"event": "db.ready", "db": store.MONGO_DB})
except Exception as exc:  # noqa: BLE001
    logger.error("database unavailable at startup",
                 extra={"event": "db.unavailable", "error": str(exc).splitlines()[0][:200]})


def _json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(
            400,
            "BadRequest",
            "Тело запроса должно быть JSON-объектом",
        )
    return data


@app.get("/")
def root():
    return jsonify({
        "service": "attendance-service",
        "version": VERSION,
        "auth": {
            "type": "JWT Bearer",
            "note": "пользователь отмечает только себя, admin — любого",
        },
        "endpoints": [
            {"method": "GET", "path": "/health"},
            {"method": "GET", "path": "/ready"},
            {"method": "GET", "path": "/metrics"},
            {"method": "POST", "path": "/attendance", "auth": True},
            {"method": "GET", "path": "/attendance/event/{event_id}"},
            {"method": "GET", "path": "/attendance/user/{user_id}", "auth": True},
        ],
    }), 200


@app.get("/health")
def health():
    """Состояние сервиса и его зависимости — events-service (ПР7)."""
    db_ok, db_error = store.ping()
    checks = {"database": {"status": "ok" if db_ok else "error", "backend": "mongodb"}}
    status_code = 200
    if not db_ok:
        checks["database"]["error"] = db_error
        status_code = 503
        logger.warning("health check failed", extra={"event": "health.fail", "dependency": "database"})
    if events_client.is_enabled():
        ok, error = events_client.check_health()
        checks["events_service"] = {"status": "ok" if ok else "error"}
        if not ok:
            checks["events_service"]["error"] = error
            status_code = 503
            logger.warning("health check failed",
                           extra={"event": "health.fail", "dependency": "events-service"})
    else:
        checks["events_service"] = {"status": "disabled"}
    return jsonify({
        "status": "ok" if status_code == 200 else "degraded",
        "service": SERVICE_NAME,
        "version": VERSION,
        "instance": socket.gethostname(),
        "checks": checks,
    }), status_code


@app.get("/ready")
def ready():
    """Готовность пода для Kubernetes: только собственная база.

    /health дополнительно проверяет events-service; если использовать его в
    readinessProbe, сбой или обновление events-service выводил бы из
    балансировки и attendance-service (каскадный отказ). Поэтому для
    readiness — отдельная проверка без внешних зависимостей.
    """
    db_ok, db_error = store.ping()
    body = {"status": "ok" if db_ok else "unavailable", "instance": socket.gethostname()}
    if not db_ok:
        body["error"] = db_error
    return jsonify(body), 200 if db_ok else 503


@app.post("/attendance")
@require_auth
def mark_attendance():
    """Отметить участие в мероприятии от имени текущего пользователя."""
    data = _json_body()
    actor = current_user()

    details = validate_attendance_payload(data)
    if details:
        raise ApiError(
            400,
            "ValidationError",
            "Ошибка валидации",
            details,
        )

    user_id = str(actor["sub"])
    requested_user_id = data.get("user_id")
    if requested_user_id is not None and str(requested_user_id) != user_id:
        if actor.get("role") != "admin":
            raise ApiError(
                403,
                "Forbidden",
                "Отмечать участие можно только от своего имени",
                [{"field": "user_id", "message": "недостаточно прав"}],
            )
        user_id = str(requested_user_id)

    _ensure_event_exists(data["event_id"])

    doc, created = store.upsert(data["event_id"], user_id, data["status"])
    record = store.serialize(doc)
    logger.info("attendance marked", extra={
        "event": "attendance.created" if created else "attendance.updated",
        "event_id": record["event_id"], "user_id": user_id, "status": record["status"],
    })
    # 201 — новая отметка, 200 — изменён статус существующей (повтор не дублирует).
    return jsonify(record), 201 if created else 200


def _ensure_event_exists(event_id):
    """Проверка события в events-service (если интеграция включена)."""
    if not events_client.is_enabled():
        return
    try:
        exists = events_client.event_exists(event_id)
    except events_client.EventsServiceUnavailable as exc:
        raise ApiError(
            503,
            "ServiceUnavailable",
            "Сервис мероприятий недоступен, повторите попытку позже",
            [{"field": "event_id", "message": str(exc)}],
        ) from exc
    if not exists:
        raise ApiError(
            404,
            "NotFound",
            "Мероприятие не найдено",
            [{"field": "event_id", "message": f"событие {event_id} не найдено"}],
        )


@app.get("/attendance/event/<event_id>")
def get_event_attendance(event_id):
    """Публичный список участников и счётчик по конкретному мероприятию."""
    counts = store.counts_for_event(event_id)
    records = [store.serialize(d) for d in store.for_event(event_id)]
    return jsonify({
        "event_id": event_id,
        "going_count": counts.get("going", 0),
        "interested_count": counts.get("interested", 0),
        "records": records,
    }), 200


@app.get("/attendance/user/<user_id>")
@require_auth
def get_user_attendance(user_id):
    """Пользователь видит только свои отметки, admin — любые."""
    actor = current_user()
    if str(actor["sub"]) != str(user_id) and actor.get("role") != "admin":
        return error_response(
            403,
            "Forbidden",
            "Просматривать чужие отметки может только администратор",
            [{"field": "user_id", "message": "недостаточно прав"}],
        )
    records = [store.serialize(d) for d in store.for_user(str(user_id))]
    return jsonify(records), 200


register_error_handlers(app)


if __name__ == "__main__":
    debug = os.environ.get("FLASK_DEBUG", "0").lower() in {"1", "true", "yes", "on"}
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5002")), debug=debug)
