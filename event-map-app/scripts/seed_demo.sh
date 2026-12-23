#!/usr/bin/env bash
# Начальные данные для демонстрации (СРС2, п. 5.3).
#
#   bash scripts/seed_demo.sh          # docker compose (порты 8000 / 5001)
#   bash scripts/seed_demo.sh --k8s    # Kubernetes: через интерфейс http://localhost:30080
#
# Создаёт через API учётные записи с разными ролями и 36 вымышленных
# мероприятий из scripts/demo_events.jsonl (5 категорий, декабрь–февраль).
# Пароль демо-учёток берётся из DEMO_PASSWORD (.env), в репозитории его нет.
# Повторный запуск безопасен: существующие учётки и события не дублируются.
# Администратор создаётся entrypoint'ом users-service из DJANGO_ADMIN_* (.env).

set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] && { set -a; . ./.env; set +a; }

if [ "${1:-}" = "--k8s" ]; then
  USERS_URL=${USERS_URL:-http://localhost:30080/api/users}
  EVENTS_URL=${EVENTS_URL:-http://localhost:30080/api/events}
fi
USERS=${USERS_URL:-http://localhost:8000}
EVENTS=${EVENTS_URL:-http://localhost:5001}
PASS=${DEMO_PASSWORD:?задайте DEMO_PASSWORD в .env (пароль демо-учёток)}
DATA=scripts/demo_events.jsonl

field() { tr -d '\n' | sed -n "s/.*\"$1\": *\"\\([^\"]*\\)\".*/\\1/p"; }
num()   { tr -d '\n' | sed -n "s/.*\"$1\": *\\([0-9][0-9]*\\).*/\\1/p"; }

register() {  # login email role
  local code
  for _ in 1 2 3 4 5 6; do  # сервис мог только что стартовать: повтор при 5xx
    code=$(printf '{"username":"%s","email":"%s","password":"%s","role":"%s"}' "$1" "$2" "$PASS" "$3" |
      curl -s -o /dev/null -w '%{http_code}' -X POST "$USERS/auth/register" \
        -H 'Content-Type: application/json' --data-binary @-)
    case "$code" in 5*|000) sleep 3 ;; *) break ;; esac
  done
  case "$code" in
    201) echo "  учётка $1 ($3) создана" ;;
    409) echo "  учётка $1 ($3) уже существует" ;;
    *)   echo "  ОШИБКА регистрации $1: HTTP $code" >&2; exit 1 ;;
  esac
}

echo "== Учётные записи"
register demo_organizer organizer@demo.example organizer
register demo_user user@demo.example user

TOKEN=$(printf '{"username":"demo_organizer","password":"%s"}' "$PASS" |
  curl -s -X POST "$USERS/auth/login" -H 'Content-Type: application/json' --data-binary @- |
  field access_token)
[ -n "$TOKEN" ] || { echo "ОШИБКА: не удалось войти как demo_organizer" >&2; exit 1; }

echo "== Мероприятия"
TOTAL=$(curl -s "$EVENTS/events?limit=1" | num total)
TOTAL=${TOTAL:-0}
NEED=$(grep -c . "$DATA")
if [ "$TOTAL" -ge "$NEED" ]; then
  echo "  в базе уже $TOTAL событий — пропуск"
else
  # Файл только дополняется в конец: если в базе уже N событий из прошлых
  # запусков, создаются строки начиная с N+1 — без дублей.
  ok=0; n=0
  # Тело передаётся через stdin (--data-binary @-): кириллица не искажается
  # и в Git Bash на Windows.
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    n=$((n + 1))
    [ "$n" -le "$TOTAL" ] && continue
    code=$(printf '%s' "$line" | curl -s -o /dev/null -w '%{http_code}' -X POST "$EVENTS/events" \
      -H 'Content-Type: application/json; charset=utf-8' -H "Authorization: Bearer $TOKEN" --data-binary @-)
    [ "$code" = 201 ] && ok=$((ok + 1)) || echo "  ОШИБКА: HTTP $code для $line" >&2
  done < "$DATA"
  echo "  создано событий: $ok"
fi
echo "== Итого в базе: $(curl -s "$EVENTS/events?limit=1" | num total) событий"
