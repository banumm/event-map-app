#!/usr/bin/env bash
# Развёртывание Event Map в Kubernetes (Docker Desktop, kind или любой кластер).
#
#   bash scripts/k8s_deploy.sh            # собрать образы и развернуть
#   SKIP_BUILD=1 bash scripts/k8s_deploy.sh
#   KIND_CLUSTER=event-map bash scripts/k8s_deploy.sh   # кластер kind (CI)
#
# Что делает:
#   1) собирает образы event-map/<сервис>:$APP_VERSION (по умолчанию 6.0.0);
#   2) создаёт namespace, Secret из локального .env (в репозитории секретов нет)
#      и ConfigMap со скриптом учётных записей MongoDB;
#   3) применяет манифесты k8s/ и ждёт готовности всех подов.
# Интерфейс после развёртывания: http://localhost:30080

set -euo pipefail
cd "$(dirname "$0")/.."

NS=event-map
VERSION=${APP_VERSION:-6.0.0}
SERVICES="users-service events-service attendance-service frontend"

command -v kubectl >/dev/null || { echo "ОШИБКА: kubectl не найден (включите Kubernetes в Docker Desktop)" >&2; exit 1; }
[ -f .env ] || { echo "ОШИБКА: нет .env — скопируйте .env.example в .env и заполните" >&2; exit 1; }
echo "== Кластер: $(kubectl config current-context)"

if [ "${SKIP_BUILD:-0}" != 1 ]; then
  echo "== Сборка образов (версия $VERSION)"
  for s in $SERVICES; do
    docker build -q --build-arg APP_VERSION="$VERSION" -t "event-map/$s:$VERSION" "./$s" >/dev/null
    # Уникальный тег по содержимому образа: кластер (в т.ч. Docker Desktop в
    # режиме kind) не возьмёт старую копию образа с тем же тегом.
    id=$(docker image inspect -f '{{.Id}}' "event-map/$s:$VERSION" | sed 's/^sha256://' | cut -c1-12)
    docker tag "event-map/$s:$VERSION" "event-map/$s:$VERSION-$id"
    eval "TAG_${s//-/_}=$VERSION-$id"
    echo "  event-map/$s:$VERSION-$id"
  done
fi
if [ -n "${KIND_CLUSTER:-}" ]; then
  echo "== Загрузка образов в kind ($KIND_CLUSTER)"
  for s in $SERVICES; do
    v="TAG_${s//-/_}"; kind load docker-image "event-map/$s:${!v:-$VERSION}" --name "$KIND_CLUSTER" >/dev/null
  done
fi

echo "== Namespace, Secret и ConfigMap"
kubectl apply -f k8s/00-namespace.yaml >/dev/null
# .env может быть сохранён в Windows с CRLF — убираем \r, иначе он попадёт в пароли.
ENV_CLEAN=$(mktemp)
trap 'rm -f "$ENV_CLEAN"' EXIT
tr -d '\r' < .env | grep -E '^[A-Za-z_][A-Za-z0-9_]*=' > "$ENV_CLEAN"
kubectl -n "$NS" create secret generic event-map-secrets --from-env-file="$ENV_CLEAN" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl -n "$NS" create configmap mongo-init --from-file=10-init-users.js=docker/mongo/init-users.js \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null

echo "== Манифесты k8s/"
# В манифестах базовый тег 6.0.0; подставляем собранный тег прямо при применении,
# чтобы под сразу запускался с нужным образом (без лишнего промежуточного rollout).
SUBST=""
for s in $SERVICES; do
  v="TAG_${s//-/_}"
  SUBST="$SUBST -e s#event-map/$s:6\\.0\\.0\$#event-map/$s:${!v:-$VERSION}#"
done
for f in k8s/*.yaml; do
  # shellcheck disable=SC2086
  sed $SUBST "$f" | kubectl apply -f -
done

echo "== Ожидание готовности"
kubectl -n "$NS" rollout status statefulset/mongo --timeout=300s
for d in users-service events-service attendance-service frontend; do
  kubectl -n "$NS" rollout status "deployment/$d" --timeout=300s
done
kubectl -n "$NS" get pods -o wide
echo
if curl -s -o /dev/null --max-time 3 http://localhost:30080/healthz; then
  # Поды готовы, но первые запросы через прокси могут прийти раньше, чем
  # обновится DNS/балансировка, — ждём, пока все три API ответят 200.
  for svc in users events attendance; do
    for _ in $(seq 1 30); do
      [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://localhost:30080/api/$svc/health")" = 200 ] && break
      sleep 2
    done
    echo "  /api/$svc/health → $(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://localhost:30080/api/$svc/health")"
  done
else
  # Docker Desktop с кластером на основе kind не пробрасывает NodePort на хост.
  echo "NodePort 30080 недоступен с хоста — откройте интерфейс через port-forward:"
  echo "  kubectl -n $NS port-forward svc/frontend 30080:8080"
  echo "  (на Windows: scripts\\windows\\open-ui.bat)"
fi
echo "Готово. Интерфейс: http://localhost:30080"
echo "Демо-данные:      bash scripts/seed_demo.sh --k8s"
