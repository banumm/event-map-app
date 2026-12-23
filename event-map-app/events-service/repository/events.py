"""
Репозиторий событий (DAO). Отвечает только за create/read/update/delete
и поиск по фильтрам в коллекции events. Никаких правил валидации и HTTP —
это зона services/api.

Каждая операция записи затрагивает один документ, а в MongoDB запись
одного документа атомарна: отдельная транзакция не нужна.
"""

from pymongo import ASCENDING, DESCENDING, ReturnDocument

from database import collection, count_query

# Поля сортировки API → поля документа.
SORT_FIELDS = {"starts_at": "starts_at", "title": "title", "created_at": "created_at"}


class EventRepository:
    def __init__(self):
        self._coll = collection("events")

    @staticmethod
    def build_filter(category=None, date_from=None, date_to=None):
        query = {}
        if category is not None:
            query["category.name"] = category
        if date_from is not None or date_to is not None:
            query["starts_at"] = {}
            if date_from is not None:
                query["starts_at"]["$gte"] = date_from
            if date_to is not None:
                query["starts_at"]["$lte"] = date_to
        return query

    def count(self, query) -> int:
        count_query()
        return self._coll.count_documents(query)

    def page(self, query, limit, offset, sort="starts_at") -> list[dict]:
        """Страница списка. sort: поле из SORT_FIELDS, «-» — по убыванию.
        Второй ключ — _id: порядок стабилен при равных значениях, страницы
        не пересекаются."""
        direction = DESCENDING if sort.startswith("-") else ASCENDING
        field = SORT_FIELDS[sort.lstrip("-")]
        count_query()
        cursor = (self._coll.find(query)
                  .sort([(field, direction), ("_id", ASCENDING)])
                  .skip(offset).limit(limit))
        return list(cursor)

    def get(self, event_id) -> dict | None:
        count_query()
        return self._coll.find_one({"_id": event_id})

    def add(self, doc: dict) -> dict:
        count_query()
        self._coll.insert_one(doc)
        return doc

    def update(self, event_id, fields: dict) -> dict | None:
        """Частичное обновление ($set); возвращает документ после изменения."""
        count_query()
        return self._coll.find_one_and_update(
            {"_id": event_id}, {"$set": fields}, return_document=ReturnDocument.AFTER,
        )

    def remove(self, event_id) -> bool:
        count_query()
        return self._coll.delete_one({"_id": event_id}).deleted_count == 1
