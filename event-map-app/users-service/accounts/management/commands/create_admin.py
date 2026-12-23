"""Создание администратора (роль admin) из командной строки.

Пример:
    python manage.py create_admin --username admin --email admin@example.com \
        --password 'StrongPass123'
"""

from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email

from accounts import store


class Command(BaseCommand):
    help = "Создаёт пользователя с ролью admin"

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--email", required=True)
        parser.add_argument("--password", required=True)

    def handle(self, *args, **options):
        username = options["username"].strip()
        email = options["email"].strip()
        password = options["password"]

        try:
            validate_email(email)
        except DjangoValidationError as exc:
            raise CommandError("Некорректный email") from exc

        if len(password) < 8:
            raise CommandError("Пароль должен содержать минимум 8 символов")

        if store.username_taken(username):
            raise CommandError("Логин уже занят")
        if store.email_taken(email):
            raise CommandError("Email уже зарегистрирован")

        try:
            user = store.create(username, email, make_password(password), role="admin")
        except store.DuplicateKeyError as exc:
            raise CommandError("Пользователь уже существует") from exc

        self.stdout.write(self.style.SUCCESS(
            f"Создан администратор {user['username']} (id={user['_id']})"
        ))
