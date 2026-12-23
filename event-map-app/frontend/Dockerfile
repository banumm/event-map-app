# frontend — веб-интерфейс Event Map (статические файлы) + обратный прокси nginx.
FROM nginx:1.27-alpine

# Значения по умолчанию — для docker compose; в Kubernetes переопределяются
# в манифесте (k8s/frontend.yaml).
ENV NGINX_RESOLVER=127.0.0.11 \
    USERS_UPSTREAM=http://users-service:8000 \
    EVENTS_UPSTREAM=http://events-service:5001 \
    ATTENDANCE_UPSTREAM=http://attendance-service:5002 \
    NGINX_ENVSUBST_FILTER=^(NGINX_RESOLVER|USERS_UPSTREAM|EVENTS_UPSTREAM|ATTENDANCE_UPSTREAM)$

# Шаблон обрабатывается envsubst при старте контейнера (/docker-entrypoint.d/).
COPY default.conf.template /etc/nginx/templates/default.conf.template
COPY html/ /usr/share/nginx/html/

# Порт 8080 — nginx не требует root для прослушивания.
EXPOSE 8080
