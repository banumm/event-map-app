"""
Репозиторий категорий (DAO). Единственный модуль, знающий, как категории
хранятся в MongoDB (коллекция categories). Маршруты и бизнес-логика не
обращаются к драйверу базы напрямую.
"""

import uuid

from pymongo import ASCENDING
from pymongo.errors import DuplicateKeyError

from database import collection, count_query, utcnow


class CategoryRepository:
    def __init__(self):
        self._coll = collection("categories")

    def get_by_name(self, name: str) -> dict | None:
        count_query()
        return self._coll.find_one({"name": name})

    def all(self) -> list[dict]:
        count_query()
        return list(self._coll.find({}, sort=[("name", ASCENDING)]))

    def create(self, name: str, slug: str | None = None) -> dict:
        doc = {"_id": str(uuid.uuid4()), "name": name, "slug": slug or name.lower(),
               "created_at": utcnow()}
        count_query()
        self._coll.insert_one(doc)
        return doc

    def get_or_create(self, name: str) -> dict:
        """Возвращает существующую категорию или создаёт новую (без гонок)."""
        category = self.get_by_name(name)
        if category is None:
            try:
                category = self.create(name)
            except DuplicateKeyError:  # параллельный запрос успел создать
                category = self.get_by_name(name)
        return category
