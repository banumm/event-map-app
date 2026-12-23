import json

import jwt
import mongomock
from django.contrib.auth.hashers import make_password
from django.conf import settings
from django.test import RequestFactory, SimpleTestCase, override_settings

from . import store
from .middleware import UnifiedErrorMiddleware
from .ratelimit import reset_limiter


class MongoTestCase(SimpleTestCase):
    """Каждый тест получает пустую MongoDB в памяти (mongomock) с индексами."""

    def setUp(self):
        super().setUp()
        store._client = mongomock.MongoClient()
        store.ensure_schema()
        reset_limiter()

    def tearDown(self):
        store._client = None
        super().tearDown()


def get_user(username):
    return store.find_by_login(username)


class AuthApiTests(MongoTestCase):
    def setUp(self):
        super().setUp()
    def post(self, path, payload):
        return self.client.post(
            path,
            data=json.dumps(payload),
            content_type="application/json",
        )

    def register(self, **overrides):
        payload = {
            "username": "alice",
            "email": "alice@example.com",
            "password": "StrongPass123",
            "role": "user",
        }
        payload.update(overrides)
        return self.post("/auth/register", payload)

    def login(self, **overrides):
        payload = {"username": "alice", "password": "StrongPass123"}
        payload.update(overrides)
        return self.post("/auth/login", payload)

    def token_for(self, user):
        response = self.login(username=user["username"])
        self.assertEqual(response.status_code, 200)
        return response.json()["access_token"]

    def test_register_hashes_password_and_returns_user(self):
        response = self.register()
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["role"], "user")
        user = get_user("alice")
        self.assertTrue(user["password_hash"].startswith("argon2$"))
        self.assertNotEqual(user["password_hash"], "StrongPass123")
        self.assertNotIn("password", user)

    def test_register_rejects_duplicate_username_and_email(self):
        self.register()
        response = self.register(email="other@example.com")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "Conflict")

        response = self.register(username="bob")
        self.assertEqual(response.status_code, 409)

    def test_register_validates_email_password_and_role(self):
        response = self.register(
            email="not-an-email",
            password="123",
            role="admin",
        )
        self.assertEqual(response.status_code, 400)
        error = response.json()["error"]
        self.assertEqual(error["code"], "ValidationError")
        fields = {item["field"] for item in error["details"]}
        self.assertEqual(fields, {"email", "password", "role"})

    def test_login_by_username_and_email_returns_jwt(self):
        self.register()
        for identifier in ("alice", "alice@example.com"):
            response = self.login(username=identifier)
            self.assertEqual(response.status_code, 200)
            token = response.json()["access_token"]
            claims = jwt.decode(
                token,
                settings.JWT_SECRET,
                algorithms=[settings.JWT_ALGORITHM],
                issuer=settings.JWT_ISSUER,
            )
            self.assertEqual(claims["role"], "user")
            self.assertEqual(claims["sub"], get_user("alice")["_id"])

    def test_login_wrong_password_returns_401(self):
        self.register()
        response = self.login(password="wrong-password")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "InvalidCredentials")

    def test_me_requires_valid_token(self):
        self.register()
        response = self.client.get("/auth/me")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "Unauthorized")

        user = get_user("alice")
        response = self.client.get(
            "/auth/me",
            HTTP_AUTHORIZATION=f"Bearer {self.token_for(user)}",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["username"], "alice")

    def test_admin_route_distinguishes_403_and_200(self):
        self.register()
        normal = get_user("alice")
        response = self.client.get(
            "/users",
            HTTP_AUTHORIZATION=f"Bearer {self.token_for(normal)}",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "Forbidden")

        admin = store.create("admin", "admin@example.com",
                             make_password("StrongPass123"), role="admin")
        response = self.client.get(
            "/users",
            HTTP_AUTHORIZATION=f"Bearer {self.token_for(admin)}",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 2)

    def test_unknown_route_uses_unified_format(self):
        response = self.client.get("/does-not-exist")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "NotFound")
        self.assertIn("details", response.json()["error"])

    def test_invalid_json_uses_unified_format(self):
        response = self.client.post(
            "/auth/register",
            data="{ not json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "BadRequest")

    def test_register_and_login_do_not_return_password_hash(self):
        response = self.register()
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("password", response.json())
        self.assertNotIn("argon2", response.content.decode())

        response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("password", response.json()["user"])
        self.assertNotIn("argon2", response.content.decode())

    def test_invalid_token_returns_401(self):
        response = self.client.get(
            "/auth/me",
            HTTP_AUTHORIZATION="Bearer not-a-jwt",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "InvalidToken")

    @override_settings(AUTH_RATE_LIMIT=2, AUTH_RATE_WINDOW_SECONDS=60)
    def test_register_rate_limit_returns_429(self):
        reset_limiter()
        self.register()
        self.register(email="other@example.com")
        response = self.register(username="third", email="third@example.com")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["error"]["code"], "TooManyRequests")
        self.assertIn("Retry-After", response)

    @override_settings(AUTH_RATE_LIMIT=1, AUTH_RATE_WINDOW_SECONDS=60)
    def test_login_rate_limit_returns_429(self):
        reset_limiter()
        self.register()
        self.assertEqual(self.login().status_code, 200)
        response = self.login()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["error"]["code"], "TooManyRequests")

    def test_unhandled_exception_returns_unified_500(self):
        request = RequestFactory().get("/boom")

        def broken_view(_request):
            raise RuntimeError("boom")

        middleware = UnifiedErrorMiddleware(broken_view)
        response = middleware(request)
        payload = json.loads(response.content.decode())
        self.assertEqual(response.status_code, 500)
        self.assertEqual(payload["error"]["code"], "InternalServerError")
        self.assertNotIn("boom", response.content.decode())


class HealthAndMetricsTests(MongoTestCase):
    """ПР7: /health отражает состояние БД, /metrics и X-Request-ID."""

    def test_health_ok_when_database_available(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["checks"]["database"]["status"], "ok")
        self.assertEqual(body["checks"]["database"]["backend"], "mongodb")

    def test_health_503_when_database_unavailable(self):
        from unittest import mock

        with mock.patch("accounts.views.store.ping", return_value=(False, "connection refused")):
            response = self.client.get("/health")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["status"], "unavailable")
        self.assertEqual(body["checks"]["database"]["status"], "error")

    def test_metrics_and_request_id(self):
        response = self.client.get("/health", HTTP_X_REQUEST_ID="demo-42")
        self.assertEqual(response["X-Request-ID"], "demo-42")
        metrics = self.client.get("/metrics").content.decode()
        self.assertIn('http_requests_total{method="GET",path="/health",status="200"}', metrics)


class MongoStorageTests(MongoTestCase):
    """Хранение в MongoDB: уникальность без учёта регистра и 503 при сбое БД."""

    def test_username_unique_case_insensitive(self):
        store.create("Alice", "a@example.com", make_password("StrongPass123"))
        self.assertTrue(store.username_taken("alice"))
        with self.assertRaises(store.DuplicateKeyError):
            store.create("ALICE", "b@example.com", make_password("StrongPass123"))

    def test_login_case_insensitive_by_email(self):
        self.client.post("/auth/register", data=json.dumps({
            "username": "bob", "email": "Bob@Example.com", "password": "StrongPass123",
        }), content_type="application/json")
        response = self.client.post("/auth/login", data=json.dumps({
            "username": "BOB@example.COM", "password": "StrongPass123",
        }), content_type="application/json")
        self.assertEqual(response.status_code, 200)

    def test_database_error_returns_503(self):
        from unittest import mock

        from pymongo.errors import ServerSelectionTimeoutError

        with mock.patch("accounts.views.store.list_all",
                        side_effect=ServerSelectionTimeoutError("no servers")):
            admin = store.create("root", "root@example.com",
                                 make_password("StrongPass123"), role="admin")
            token = self.client.post("/auth/login", data=json.dumps({
                "username": admin["username"], "password": "StrongPass123",
            }), content_type="application/json").json()["access_token"]
            response = self.client.get("/users", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "ServiceUnavailable")
        self.assertNotIn("no servers", response.content.decode())

    def test_get_user_by_uuid_and_404(self):
        user = store.create("carol", "c@example.com", make_password("StrongPass123"))
        response = self.client.get(f"/users/{user['_id']}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["username"], "carol")
        self.assertEqual(self.client.get("/users/unknown-id").status_code, 404)
