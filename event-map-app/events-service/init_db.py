"""Подготовка MongoDB для events-service (аналог `alembic upgrade head`).

Создаёт коллекции с валидатором $jsonSchema, индексы и справочник категорий.
Идемпотентно: запускается при каждом старте контейнера (docker-entrypoint.sh).
"""

import json

from database import connect_and_log, ensure_schema, get_db
from services import seed_categories


def main():
    backend, url = connect_and_log()
    ensure_schema()
    seed_categories()
    db = get_db()
    print(json.dumps({
        "level": "INFO", "service": "events-service", "event": "db.ready",
        "backend": backend, "url": url,
        "collections": sorted(db.list_collection_names()),
        "event_indexes": sorted(db.events.index_information()),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
