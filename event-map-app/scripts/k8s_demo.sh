#!/usr/bin/env bash
# Демонстрация для экзамена: независимое масштабирование и обновление одного
# сервиса без остановки второго (Kubernetes).
#
#   bash scripts/k8s_demo.sh scale      # attendance-service: 1 → 3 реплики → 1
#   bash scripts/k8s_demo.sh update     # events-service: новая версия образа,
#                                       # attendance-service продолжает работать
#   bash scripts/k8s_demo.sh rollback   # откат events-service на прошлую версию
#   bash scripts/k8s_demo.sh all        # scale + update
#
# Во время каждого шага фоном идут запросы через интерфейс (http://localhost:30080)
# к обоим сервисам; в конце печатается, сколько запросов не прошло (ожидается 0).
# KIND_CLUSTER=<имя> — для кластера kind (образ загружается в кластер).

set -euo pipefail
cd "$(dirname "$0")/.."
STEP_FAILED=0

NS=event-map
BASE=${BASE_URL:-http://localhost:30080}
NEW_VERSION=${NEW_VERSION:-6.0.1}
LOG=$(mktemp)
trap 'kill "${PROBE_PID:-}" 2>/dev/null || true; rm -f "$LOG"' EXIT

pods() { kubectl -n "$NS" get pods -l "app=$1" --no-headers -o custom-columns=POD:.metadata.name,STATUS:.status.phase,READY:.status.containerStatuses[0].ready,RESTARTS:.status.containerStatuses[0].restartCount,IMAGE:.spec.containers[0].image; }

probe_start() {  # непрерывные запросы к events-service и attendance-service
  : > "$LOG"
  (
    while true; do
      e=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$BASE/api/events/events?limit=1" || true)
      a=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$BASE/api/attendance/ready" || true)
      echo "$e $a" >> "$LOG"
      sleep 0.3
    done
  ) &
  PROBE_PID=$!
}

probe_stop() {
  kill "$PROBE_PID" 2>/dev/null || true
  wait "$PROBE_PID" 2>/dev/null || true
  local total ev_fail at_fail
  total=$(wc -l < "$LOG" | tr -d ' ')
  ev_fail=$(awk '$1 != 200' "$LOG" | wc -l | tr -d ' ')
  at_fail=$(awk '$2 != 200' "$LOG" | wc -l | tr -d ' ')
  echo "  запросов во время шага: $total; ошибок events-service: $ev_fail; ошибок attendance-service: $at_fail"
  if [ "$ev_fail" != 0 ] || [ "$at_fail" != 0 ]; then
    echo "  коды неуспешных ответов (events attendance):"; awk '$1 != 200 || $2 != 200' "$LOG" | sort | uniq -c
    STEP_FAILED=1
  fi
}

versions() {  # какие версии отвечают через балансировщик сервиса
  for _ in 1 2 3 4 5 6; do
    curl -s --max-time 3 "$BASE/api/$1/health" | sed -n 's/.*"version": *"\([^"]*\)".*"instance": *"\([^"]*\)".*/  \2 → \1/p;s/.*"instance": *"\([^"]*\)".*"version": *"\([^"]*\)".*/  \1 → \2/p' | head -1
  done | sort | uniq -c
}

scale() {
  echo "=== 1. Масштабирование attendance-service (events-service не трогаем)"
  echo "-- events-service до:"; pods events-service
  probe_start
  kubectl -n "$NS" scale deployment/attendance-service --replicas=3
  kubectl -n "$NS" rollout status deployment/attendance-service --timeout=180s
  echo "-- attendance-service: 3 реплики"; pods attendance-service
  echo "-- кто отвечает на /api/attendance/ready:"
  for _ in 1 2 3 4 5 6 7 8 9; do curl -s "$BASE/api/attendance/ready" | sed -n 's/.*"instance": *"\([^"]*\)".*/\1/p'; done | sort | uniq -c
  kubectl -n "$NS" scale deployment/attendance-service --replicas=1
  kubectl -n "$NS" rollout status deployment/attendance-service --timeout=180s
  for _ in $(seq 1 30); do  # ждём, пока лишние поды завершатся (preStop 5 с)
    [ "$(pods attendance-service | grep -c .)" = 1 ] && break; sleep 1
  done
  echo "-- events-service после (те же поды, без перезапусков):"; pods events-service
  probe_stop
}

update() {
  echo "=== 2. Обновление events-service до $NEW_VERSION (attendance-service работает)"
  echo "-- attendance-service до:"; pods attendance-service
  echo "-- версии events-service до:"; versions events
  docker build -q --build-arg APP_VERSION="$NEW_VERSION" -t "event-map/events-service:$NEW_VERSION" ./events-service >/dev/null
  local id tag
  id=$(docker image inspect -f '{{.Id}}' "event-map/events-service:$NEW_VERSION" | sed 's/^sha256://' | cut -c1-12)
  tag="$NEW_VERSION-$id"
  docker tag "event-map/events-service:$NEW_VERSION" "event-map/events-service:$tag"
  [ -n "${KIND_CLUSTER:-}" ] && kind load docker-image "event-map/events-service:$tag" --name "$KIND_CLUSTER" >/dev/null
  probe_start
  kubectl -n "$NS" set image deployment/events-service "events-service=event-map/events-service:$tag"
  kubectl -n "$NS" rollout status deployment/events-service --timeout=180s
  sleep 2
  probe_stop
  echo "-- версии events-service после:"; versions events
  echo "-- attendance-service после (те же поды, без перезапусков):"; pods attendance-service
  kubectl -n "$NS" rollout history deployment/events-service | tail -n 3
}

rollback() {
  echo "=== Откат events-service на предыдущую ревизию"
  probe_start
  kubectl -n "$NS" rollout undo deployment/events-service
  kubectl -n "$NS" rollout status deployment/events-service --timeout=180s
  sleep 2
  probe_stop
  versions events
}

case "${1:-all}" in
  scale) scale ;;
  update) update ;;
  rollback) rollback ;;
  all) scale; echo; update ;;
  *) echo "использование: $0 scale|update|rollback|all" >&2; exit 2 ;;
esac
[ "$STEP_FAILED" = 0 ]
