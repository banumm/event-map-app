"""Общие фикстуры тестов events-service.

Тесты используют MongoDB в памяти процесса (mongomock, MONGO_URL=mongomock://):
коллекции и индексы создаются тем же ensure_schema(), что и в контейнере.
Перед каждым тестом коллекция events очищается, кэш сбрасывается, поэтому
тесты не зависят от порядка выполнения.
"""

import os
import sys
from pathlib import Path

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT))

os.environ["MONGO_URL"] = "mongomock://"
os.environ["MONGO_DB"] = "events_test"
os.environ["JWT_SECRET"] = "test-jwt-secret"
os.environ["JWT_ALGORITHM"] = "HS256"
os.environ["JWT_ISSUER"] = "event-map-users-service"
os.environ["EVENTS_CACHE_TTL_SECONDS"] = "60"
os.environ["EVENTS_CACHE_STALE_SECONDS"] = "300"


from app import app as flask_app  # noqa: E402
from cache import events_cache  # noqa: E402
from database import collection  # noqa: E402
from services import reset_cache_sync  # noqa: E402


@pytest.fixture(scope="session")
def app():
    flask_app.config.update(TESTING=True)
    return flask_app


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def clean_database():
    collection("events").delete_many({})
    collection("cache_state").delete_many({})
    # Коллекция очищается в обход сервиса — кэш тоже сбрасываем вручную.
    events_cache.clear()
    reset_cache_sync()
    yield
