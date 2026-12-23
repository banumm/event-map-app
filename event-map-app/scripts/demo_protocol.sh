#!/usr/bin/env bash
# Пробный прогон демонстрации по регламенту СРС2 (таблица 4, приложение Б).
#
#   bash scripts/demo_protocol.sh                 # полный прогон с чистого состояния
#   bash scripts/demo_protocol.sh --skip-tests    # без шага 13 «тесты» (например, в CI)
#   TESTS_LOG=docs/test-run.txt bash scripts/demo_protocol.sh   # взять вывод уже выполненных тестов
#
# Требуется заполненный .env (MONGO_*, *_DB_PASSWORD, JWT_SECRET,
# DJANGO_SECRET_KEY, DJANGO_ADMIN_*, DEMO_PASSWORD). ВНИМАНИЕ: шаг 1 удаляет контейнеры и тома
# проекта (docker compose down -v) — данные демо-базы будут пересозданы.
#
# Результат: таблица фактических результатов в docs/demo-protocol.md
# (графы «Шаг / Проверяемое действие / Ожидаемый результат / Фактический результат»).

set -uo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)
[ -f .env ] || { echo "Нет .env — скопируйте .env.example и заполните" >&2; exit 1; }
set -a; . ./.env; set +a

SKIP_TESTS=0
for a in "$@"; do [ "$a" = "--skip-tests" ] && SKIP_TESTS=1; done

USERS=http://localhost:8000
EVENTS=http://localhost:5001
OUT=docs/demo-protocol.md
RUN=$(date +%s)
ROWS=()
FAILS=0

# ------------------------------------------------------------------ helpers
http() {  # METHOD URL [BODY] [TOKEN] → тело в /tmp/demo_body, код в $CODE, заголовки в /tmp/demo_headers
  local args=(-s -o /tmp/demo_body -D /tmp/demo_headers -w '%{http_code}' -X "$1" "$2" -H "X-Request-ID: demo-$RUN")
  [ -n "${4:-}" ] && args+=(-H "Authorization: Bearer $4")
  : > /tmp/demo_body
  if [ -n "${3:-}" ]; then
    CODE=$(printf '%s' "$3" | curl "${args[@]}" -H 'Content-Type: application/json' --data-binary @- 2>/dev/null) || true
  else
    CODE=$(curl "${args[@]}" 2>/dev/null) || true
  fi
  [ -n "$CODE" ] || CODE=000
}
field() { tr -d '\n' < /tmp/demo_body | sed -n "s/.*\"$1\": *\"\\([^\"]*\\)\".*/\\1/p"; }
num()   { tr -d '\n' < /tmp/demo_body | sed -n "s/.*\"$1\": *\\([0-9][0-9]*\\).*/\\1/p"; }
items() { tr -d '\n' < /tmp/demo_body | grep -o '"organizer_id"' | wc -l | tr -d ' '; }
xcache() { tr -d '\r' < /tmp/demo_headers | awk -F': ' 'tolower($1)=="x-cache"{print $2}'; }
token() {  # user → access_token
  http POST "$USERS/auth/login" "{\"username\":\"$1\",\"password\":\"$2\"}"
  field access_token
}
mongo_js() {  # БАЗА 'JS' → вывод mongosh (под администратором кластера)
  docker compose exec -T mongo mongosh --quiet -u "$MONGO_ROOT_USER" -p "$MONGO_ROOT_PASSWORD" \
    --authenticationDatabase admin "$1" --eval "$2" 2>&1 | tr -d '\r'
}

row() {  # шаг действие ожидаемо факт ok(0/1)
  local mark="✔"
  [ "$5" = 1 ] || { mark="✘"; FAILS=$((FAILS + 1)); }
  ROWS+=("| $1 | $2 | $3 | $4 $mark |")
  printf '[%s] %-3s %s → %s\n' "$mark" "$1" "$2" "$4"
}
ok_if() { [ "$1" = "$2" ] && echo 1 || echo 0; }

# ------------------------------------------------------------------ 1
docker compose down -v --remove-orphans >/dev/null 2>&1
C=$(docker compose ps -a -q 2>/dev/null | grep -c . || true)
V=$(docker volume ls -q --filter "label=com.docker.compose.project=event-map" | grep -c . || true)
row 1 "Чистое состояние окружения" "Контейнеры и тома проекта отсутствуют" "контейнеров: $C, томов: $V" "$([ "$C" = 0 ] && [ "$V" = 0 ] && echo 1 || echo 0)"

# ------------------------------------------------------------------ 2
docker compose up -d --build --wait --wait-timeout 300 >/tmp/demo_up.log 2>&1
UP=$?
HEALTHY=$(docker compose ps --format '{{.Service}} {{.Health}}' | grep -c healthy || true)
IDX_EV=$(mongo_js events_db 'print(db.events.getIndexes().length)' | tail -1)
IDX_US=$(mongo_js users_db 'print(db.users.getIndexes().length)' | tail -1)
row 2 "Запуск docker compose up" "Контейнеры запущены, схема БД подготовлена" \
  "exit $UP; healthy: $HEALTHY из 5; индексов events: $IDX_EV, users: $IDX_US" \
  "$([ "$UP" = 0 ] && [ "$HEALTHY" = 5 ] && [ "${IDX_EV:-0}" -ge 5 ] && [ "${IDX_US:-0}" -ge 3 ] && echo 1 || echo 0)"
bash scripts/seed_demo.sh > /tmp/demo_seed.log 2>&1
SEEDED=$(grep -o 'Итого в базе: [0-9]*' /tmp/demo_seed.log | grep -o '[0-9]*$')
echo "    демо-данные: $SEEDED событий, учётки demo_organizer / demo_user / ${DJANGO_ADMIN_USERNAME:-admin}"

# ------------------------------------------------------------------ 3
http GET "$EVENTS/health"
DB=$(tr -d '\n ' < /tmp/demo_body | sed -n 's/.*"database":{[^}]*"status":"\([a-z]*\)".*/\1/p')
row 3 "Запрос GET /health" "Код 200, база данных доступна" "$CODE, checks.database.status = $DB" "$([ "$CODE" = 200 ] && [ "$DB" = ok ] && echo 1 || echo 0)"

# ------------------------------------------------------------------ 4
U="check_$RUN"
http POST "$USERS/auth/register" "{\"username\":\"$U\",\"email\":\"$U@demo.example\",\"password\":\"$DEMO_PASSWORD\",\"role\":\"user\"}"
REG=$CODE; REG_PW=$(grep -c '"password"' /tmp/demo_body || true)
http POST "$USERS/auth/login" "{\"username\":\"$U\",\"password\":\"$DEMO_PASSWORD\"}"
LOG=$CODE; TOK=$(field access_token); LOG_PW=$(grep -c '"password"' /tmp/demo_body || true)
row 4 "Регистрация и вход пользователя" "Токен выдан, пароль не возвращается" \
  "регистрация $REG, вход $LOG, JWT ${#TOK} симв.; поле password в ответах: $((REG_PW + LOG_PW))" \
  "$([ "$REG" = 201 ] && [ "$LOG" = 200 ] && [ -n "$TOK" ] && [ $((REG_PW + LOG_PW)) = 0 ] && echo 1 || echo 0)"

ORG=$(token demo_organizer "$DEMO_PASSWORD")
USR=$(token demo_user "$DEMO_PASSWORD")
ADM=$(token "${DJANGO_ADMIN_USERNAME:-admin}" "${DJANGO_ADMIN_PASSWORD:-}")

# ------------------------------------------------------------------ 5
EV='{"title":"Demo concert","description":"Protocol run","lat":43.2389,"lng":76.8897,"starts_at":"2026-12-24T19:00:00Z","category":"concert"}'
http POST "$EVENTS/events" "$EV" "$ORG"; C1=$CODE; ID=$(field id)
http GET "$EVENTS/events/$ID"; C2=$CODE
http PATCH "$EVENTS/events/$ID" '{"title":"Demo concert (moved)"}' "$ORG"; C3=$CODE; T3=$(field title)
http DELETE "$EVENTS/events/$ID" "" "$ORG"; C4=$CODE
http GET "$EVENTS/events/$ID"; C5=$CODE
row 5 "Полный цикл CRUD основного ресурса" "201, 200, 200, 204; после удаления 404" \
  "POST $C1, GET $C2, PATCH $C3 (title: $T3), DELETE $C4, GET $C5" \
  "$([ "$C1$C2$C3$C4$C5" = 201200200204404 ] && echo 1 || echo 0)"

# ------------------------------------------------------------------ 6
http POST "$EVENTS/events" '{"title":"x","lat":200}' "$ORG"
ERR=$(field code); NDET=$(tr -d '\n' < /tmp/demo_body | grep -o '"field"' | wc -l | tr -d ' ')
row 6 "Некорректный запрос" "Код 400 или 422, единый формат ошибки" "$CODE, error.code = $ERR, details: $NDET полей" "$([ "$CODE" = 400 ] && [ "$ERR" = ValidationError ] && echo 1 || echo 0)"

# ------------------------------------------------------------------ 7, 8
http POST "$EVENTS/events" "$EV"; N1=$CODE; E1=$(field code)
row 7 "Защищённый эндпоинт без токена" "Код 401" "POST /events → $N1 ($E1)" "$(ok_if "$N1" 401)"
http POST "$EVENTS/events" "$EV" "$USR"; N2=$CODE; E2=$(field code)
http POST "$EVENTS/events" "$EV" "$ADM"; N3=$CODE; AID=$(field id)
[ -n "$AID" ] && http DELETE "$EVENTS/events/$AID" "" "$ADM"
row 8 "Защищённый эндпоинт с недостаточной ролью" "Код 403" "роль user → $N2 ($E2); роль admin → $N3" "$([ "$N2" = 403 ] && [ "$N3" = 201 ] && echo 1 || echo 0)"

# ------------------------------------------------------------------ 9
http GET "$EVENTS/events?category=meetup&limit=2&page=2&sort=-starts_at"
row 9 "Список с пагинацией и фильтром" "Ограниченный и отфильтрованный набор" \
  "GET /events?category=meetup&limit=2&page=2&sort=-starts_at → $CODE, записей на странице: $(items), total: $(num total), page: $(num page)" \
  "$([ "$CODE" = 200 ] && [ "$(items)" = 2 ] && echo 1 || echo 0)"

# ------------------------------------------------------------------ 10, 11 (ПР6)
http GET "$EVENTS/events?limit=7"; K1=$(xcache)
http GET "$EVENTS/events?limit=7"; K2=$(xcache)
HITLOG=$(docker compose logs --no-color --no-log-prefix events-service 2>/dev/null | grep '"cache.hit"' | grep -c 'limit=7' || true)
row 10 "Сценарий ПР6 (кэш): успешный путь" "Ожидаемый результат и записи в журнале" \
  "1-й запрос X-Cache: $K1, 2-й: $K2; в журнале cache.hit: $HITLOG" "$([ "$K1" = MISS ] && [ "$K2" = HIT ] && echo 1 || echo 0)"

BEFORE=$(curl -s "$EVENTS/events?limit=1" | tr -d '\n' | sed -n 's/.*"total": *\([0-9]*\).*/\1/p')
docker compose stop mongo >/dev/null 2>&1; sleep 2
http GET "$EVENTS/events?limit=7"; S1=$CODE; K3=$(xcache)
http GET "$EVENTS/events?limit=9"; S2=$CODE; E3=$(field code)
UNAV=$(docker compose logs --no-color --no-log-prefix events-service 2>/dev/null | grep -c '"db.unavailable"' || true)
row 11 "Сценарий ПР6 (кэш): ошибочный путь — БД остановлена" "Корректная обработка сбоя, запись в журнале" \
  "из кэша: $S1 $K3; без кэша: $S2 $E3; в журнале db.unavailable: $UNAV" \
  "$([ "$S1" = 200 ] && [ "$S2" = 503 ] && [ "$UNAV" -ge 1 ] && echo 1 || echo 0)"

# ------------------------------------------------------------------ 12
http GET "$EVENTS/health"; H=$CODE; HS=$(field status)
RUNNING=$(docker compose ps --format '{{.Service}} {{.State}}' | grep -c '^events-service running' || true)
row 12 "Остановка БД, повторный GET /health" "Приложение работает, сообщается о деградации" \
  "/health → $H, status = $HS; контейнер events-service запущен: $([ "$RUNNING" = 1 ] && echo да || echo нет)" \
  "$([ "$H" = 503 ] && [ "$RUNNING" = 1 ] && echo 1 || echo 0)"

docker compose start mongo >/dev/null 2>&1
for _ in $(seq 1 40); do http GET "$EVENTS/health"; [ "$CODE" = 200 ] && break; sleep 2; done
docker compose restart >/dev/null 2>&1
docker compose up -d --wait --wait-timeout 180 >/dev/null 2>&1
AFTER=$(curl -s "$EVENTS/events?limit=1" | tr -d '\n' | sed -n 's/.*"total": *\([0-9]*\).*/\1/p')
row 12a "Восстановление БД и перезапуск контейнеров" "Ранее созданные записи доступны" \
  "/health → $CODE; событий до остановки: $BEFORE, после перезапуска: $AFTER" "$([ -n "$BEFORE" ] && [ "$BEFORE" = "$AFTER" ] && echo 1 || echo 0)"

# ------------------------------------------------------------------ 13
if [ -n "${TESTS_LOG:-}" ] && [ -f "$TESTS_LOG" ]; then
  # Тесты уже запущены снаружи (на Windows — из .bat через docker run), берём их вывод.
  cp "$TESTS_LOG" /tmp/demo_tests.log
  TR=$(grep -oE 'TESTS_EXIT=[0-9]+' /tmp/demo_tests.log | tail -1 | cut -d= -f2); TR=${TR:-1}
  PASSED=$(grep -oE '[0-9]+ passed' /tmp/demo_tests.log | awk '{s+=$1} END{print s+0}')
  DJ=$(grep -oE 'Ran [0-9]+ tests' /tmp/demo_tests.log | grep -oE '[0-9]+' | awk '{s+=$1} END{print s+0}')
  TESTS="код выхода $TR; pytest: $PASSED passed, Django: $DJ tests OK"
elif [ "$SKIP_TESTS" = 0 ]; then
  HOSTDIR=$ROOT; command -v cygpath >/dev/null && HOSTDIR=$(cygpath -w "$ROOT")
  MSYS_NO_PATHCONV=1 docker run --rm -v "$HOSTDIR:/src" -w /src python:3.12-slim bash -c \
    "pip install -q --disable-pip-version-check -r users-service/requirements.txt -r events-service/requirements.txt -r attendance-service/requirements.txt -r requirements-dev.txt >/dev/null 2>&1 && python scripts/run_tests.py" \
    > /tmp/demo_tests.log 2>&1
  TR=$?
  PASSED=$(grep -oE '[0-9]+ passed' /tmp/demo_tests.log | awk '{s+=$1} END{print s+0}')
  DJ=$(grep -oE 'Ran [0-9]+ tests' /tmp/demo_tests.log | grep -oE '[0-9]+' | awk '{s+=$1} END{print s+0}')
  TESTS="код выхода $TR; pytest: $PASSED passed, Django: $DJ tests OK"
else
  TR=0; TESTS="выполняются в job «Tests + coverage» CI"
fi
CI=$(curl -s "https://api.github.com/repos/banumm/event-map-app/actions/runs?branch=main&per_page=1" | tr -d '\n' |
     sed -n 's/.*"head_sha": *"\([0-9a-f]\{7\}\)[^"]*".*"conclusion": *"\{0,1\}\([a-z_]*\).*/\1 \2/p')
row 13 "Запуск тестов и статус конвейера CI" "Тесты пройдены, последний запуск успешен" "$TESTS; CI (main): ${CI:-нет данных}" "$([ "$TR" = 0 ] && echo 1 || echo 0)"

# ------------------------------------------------------------------ доп. проверки (ПР3, ПР4)
# Вставка в обход API прямо в MongoDB: широта 999 вне диапазона [-90, 90].
CK=$(mongo_js events_db 'try { db.events.insertOne({_id:"x",title:"Check",description:"x",location:{type:"Point",coordinates:[0.0,999.0]},starts_at:new Date(),category:{id:"c",name:"concert"},organizer_id:"o",created_at:new Date(),updated_at:new Date()}); print("ВСТАВЛЕНО") } catch (e) { print("код " + e.code + ": " + e.errmsg) }' | tail -1)
row 14 "Модель данных: валидатор \$jsonSchema (lat = 999)" "Вставка в обход API отклонена самой MongoDB" "$CK" "$(echo "$CK" | grep -q 'Document failed validation' && echo 1 || echo 0)"
EVID=$(curl -s "$EVENTS/events?limit=1" | tr -d '\n' | sed -n 's/.*"id": *"\([^"]*\)".*/\1/p')
http POST "http://localhost:5002/attendance" "{\"event_id\":\"$EVID\",\"status\":\"going\"}" "$USR"; A1=$CODE
http POST "http://localhost:5002/attendance" "{\"event_id\":\"$EVID\",\"status\":\"interested\"}" "$USR"; A2=$CODE
NREC=$(curl -s "http://localhost:5002/attendance/event/$EVID" | tr -d '\n' | grep -o '"user_id"' | wc -l | tr -d ' ')
row 15 "Уникальный индекс (event_id, user_id)" "Повторная отметка меняет статус, а не дублирует запись" \
  "1-я отметка $A1, повторная $A2; записей пользователя по событию: $NREC" "$([ "$A1$A2" = 201200 ] && [ "$NREC" = 1 ] && echo 1 || echo 0)"
HASH=$(mongo_js users_db 'print(db.users.findOne({username:"demo_user"}).password_hash.slice(0, 30))' | tail -1)
row 16 "ПР4: хранение пароля" "В БД только хеш" "users.password_hash = ${HASH}…" "$(echo "$HASH" | grep -q '^argon2' && echo 1 || echo 0)"

# ------------------------------------------------------------------ протокол
# Корень репозитория — на уровень выше папки проекта (так и в CI, и в локальном клоне).
COMMIT=$(git -C "$ROOT/.." rev-parse --short HEAD 2>/dev/null || echo "?")
BRANCH=$(git -C "$ROOT/.." rev-parse --abbrev-ref HEAD 2>/dev/null || echo "?")
{
  echo "# Протокол демонстрации рабочей модели (СРС2, приложение Б)"
  echo
  echo "Пробный прогон: $(date '+%d.%m.%Y %H:%M'), ветка \`$BRANCH\`, коммит \`$COMMIT\`, скрипт \`scripts/demo_protocol.sh\`."
  echo "Демо-данные: $SEEDED событий (\`scripts/demo_events.jsonl\`), учётки \`demo_organizer\` (organizer), \`demo_user\` (user), \`${DJANGO_ADMIN_USERNAME:-admin}\` (admin)."
  echo
  echo "| Шаг | Проверяемое действие | Ожидаемый результат | Фактический результат |"
  echo "|---|---|---|---|"
  printf '%s\n' "${ROWS[@]}"
  echo
  echo "Итог: ошибок $FAILS."
} > "$OUT"
echo
echo "Протокол записан в $OUT. Ошибок: $FAILS"
[ "$FAILS" -eq 0 ]
