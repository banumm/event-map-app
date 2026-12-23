"""Подготовка MongoDB: коллекция users с валидатором $jsonSchema и индексы.

Аналог миграций для документной БД: команда идемпотентна, её безопасно
запускать при каждом старте контейнера (docker-entrypoint.sh).
"""

from django.core.management.base import BaseCommand

from accounts import store


class Command(BaseCommand):
    help = "Создаёт коллекцию users, валидатор схемы и индексы в MongoDB"

    def handle(self, *args, **options):
        store.ensure_schema()
        indexes = sorted(store.users().index_information())
        self.stdout.write(self.style.SUCCESS("MongoDB готова, индексы: " + ", ".join(indexes)))
