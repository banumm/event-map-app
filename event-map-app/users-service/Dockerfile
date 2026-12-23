# users-service — образ приложения (ПР7)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_SETTINGS_MODULE=config.settings \
    PORT=8000

# Версия образа видна в /health: по ней проверяется обновление в Kubernetes.
ARG APP_VERSION=6.0.0
ENV APP_VERSION=${APP_VERSION}

WORKDIR /app
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --home-dir /app app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY --chown=10001:10001 . .
RUN chmod +x docker-entrypoint.sh

# Числовой UID: Kubernetes (runAsNonRoot) может проверить, что это не root.
USER 10001
EXPOSE 8000

ENTRYPOINT ["./docker-entrypoint.sh"]
# Один воркер: rate limiter /auth/* хранит счётчики в памяти процесса.
CMD ["sh", "-c", "exec gunicorn config.wsgi:application --bind 0.0.0.0:${PORT} --workers 1 --threads 4 --timeout 30 --graceful-timeout 10"]
