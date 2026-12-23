# Event Map App

[![CI](https://github.com/banumm/event-map-app/actions/workflows/ci.yml/badge.svg)](https://github.com/banumm/event-map-app/actions/workflows/ci.yml)

Приложение-карта локальных мероприятий: пользователи находят события рядом с собой
(концерты, лекции, выставки, встречи) на карте, фильтруют по дате и категории,
отмечают участие. Организаторы публикуют события и видят отклик аудитории.

Подробнее о бизнес-задаче и user stories — в [docs/requirements.md](docs/requirements.md).

**Итоговая версия (экзамен):** два вида микросервисов — **Django** (users-service) и
**Flask** (events-service, attendance-service), база данных **MongoDB**, JWT и роли,
**Docker**, развёртывание в **Kubernetes**, тесты и CI. Для демонстрации есть
**веб-интерфейс** (карта, вход, создание событий, отметки участия, журнал API).

## Быстрый старт

### Kubernetes (Docker Desktop) — режим демонстрации на экзамене

Требования: Docker Desktop с включённым Kubernetes (Settings → Kubernetes → Enable
Kubernetes), Git Bash на Windows.

```bash
cp .env.example .env              # заполнить пароли и секреты (латиница и цифры)
bash scripts/k8s_deploy.sh        # собрать образы и развернуть в namespace event-map
bash scripts/seed_demo.sh --k8s   # демо-данные: учётки с ролями и 20 мероприятий
```

Интерфейс: **http://localhost:30080**. Если Kubernetes в Docker Desktop работает в режиме
kind (узел `desktop-control-plane`), NodePort на компьютер не пробрасывается — откройте
интерфейс через `kubectl -n event-map port-forward svc/frontend 30080:8080`
(на Windows — `scripts\windows\open-ui.bat`, окно port-forward не закрывать). Проверка:

```bash
kubectl -n event-map get pods
bash scripts/smoke_test.sh --k8s  # сквозная проверка через интерфейс
bash scripts/k8s_demo.sh scale    # attendance-service 1 → 3 → 1, events-service не трогаем
bash scripts/k8s_demo.sh update   # новая версия events-service, attendance-service работает
bash scripts/k8s_demo.sh rollback # откат events-service
```

Удалить всё из кластера: `kubectl delete namespace event-map`.

### Docker Compose

```bash
cp .env.example .env
docker compose up -d --build --wait
bash scripts/seed_demo.sh
bash scripts/smoke_test.sh        # с --db-down — ещё и отказ базы данных
```

Интерфейс: **http://localhost:8090** (порт меняется переменной `FRONTEND_PORT` в `.env`). API напрямую (для Postman / curl):

| Сервис | URL |
|---|---|
| users-service | http://localhost:8000/health |
| events-service | http://localhost:5001/health, `/metrics` |
| attendance-service | http://localhost:5002/health |

Остановка: `docker compose down` (данные MongoDB сохраняются в томе `mongodata`),
`docker compose down -v` — с удалением данных.

## Архитектура

```mermaid
flowchart LR
  B[Браузер] -->|HTTP :30080 / :8090| F[frontend<br/>nginx + веб-интерфейс]
  F -->|/api/users| U[users-service<br/>Django]
  F -->|/api/events| E[events-service<br/>Flask ×2 реплики]
  F -->|/api/attendance| A[attendance-service<br/>Flask]
  A -->|GET /events/id<br/>тайм-аут, повторы| E
  U --> MU[(users_db)]
  E --> ME[(events_db)]
  A --> MA[(attendance_db)]
  subgraph M[MongoDB 7 · StatefulSet + PVC]
    MU
    ME
    MA
  end
```

- Браузер обращается только к **frontend** (nginx): он отдаёт интерфейс и проксирует
  `/api/*` к сервисам — один origin, без CORS. Внутренний `GET /users/{id}` (с email)
  наружу закрыт.
- **users-service** выдаёт JWT; events и attendance проверяют подпись, срок и роль
  локально общим секретом, без обращения к users-service.
- **attendance-service** перед отметкой проверяет, что событие существует, через
  `GET /events/{id}` (`attendance-service/events_client.py`: тайм-аут, повторы, `503`).
- **Своя база у каждого сервиса** (database per service) в одном экземпляре MongoDB
  и своя учётная запись, которая видит только свою базу
  ([docker/mongo/init-users.js](docker/mongo/init-users.js)).

| Сервис | Ответственность | Данные (MongoDB) | Стек | Порт |
|---|---|---|---|---|
| **users-service** | Регистрация, вход, JWT, роли (user / organizer / admin) | `users_db.users` | Django 5 | 8000 |
| **events-service** | CRUD мероприятий, фильтры, сортировка, кэш | `events_db.events`, `categories`, `cache_state` | Flask 3 | 5001 |
| **attendance-service** | Отметки «пойду / интересно / не пойду», счётчики | `attendance_db.attendance` | Flask 3 | 5002 |
| **frontend** | Веб-интерфейс, обратный прокси | — | nginx 1.27 | 8080 |

**Почему такой стек:** Flask — лёгкий REST без лишнего для простых CRUD-сервисов;
Django — готовые хэширование паролей (Argon2), валидаторы, middleware и management-команды
для сервиса учётных записей. ORM Django не используется: данные в MongoDB.

## Модель данных MongoDB

Документы, а не таблицы: категория мероприятия **встроена** в документ события
(`category: {id, name}`) — список и фильтр читаются одним запросом без соединений;
справочник `categories` хранится отдельно. Координаты — GeoJSON-точка
(`location: {type: "Point", coordinates: [lng, lat]}`) с индексом `2dsphere`.
Структуру документов дополнительно проверяет сама MongoDB — **валидатор `$jsonSchema`**
у каждой коллекции: документ с широтой 999 или ролью «superuser» отклоняется, даже если
обойти API. Схема и индексы создаются при старте контейнера (`init_db`) — идемпотентно,
как миграции. Подробно: [events-service/docs/db_schema.md](events-service/docs/db_schema.md).

| Коллекция | Ключевые поля | Индексы |
|---|---|---|
| `users_db.users` | `_id` (UUID), `username`, `email`, `password_hash`, `role`, `created_at` | уникальные `username_lower`, `email_lower` |
| `events_db.events` | `_id`, `title`, `description`, `location`, `starts_at`, `category{id,name}`, `organizer_id` | `starts_at`, `category.name+starts_at`, `organizer_id`, `location` (2dsphere) |
| `events_db.categories` | `_id`, `name`, `slug` | уникальные `name`, `slug` |
| `attendance_db.attendance` | `_id`, `event_id`, `user_id`, `status` | уникальный `(event_id, user_id)` |

## Kubernetes

Манифесты — [k8s/](k8s/): namespace `event-map`, ConfigMap, **Secret создаётся
скриптом из локального `.env`** (в репозитории секретов нет), MongoDB — StatefulSet с
PersistentVolumeClaim, сервисы — Deployment + Service.

- **Обновление без простоя**: `RollingUpdate` с `maxUnavailable: 0`, `maxSurge: 1`;
  под получает трафик только после `readinessProbe` (`/health` — с проверкой своей БД).
- **Независимость сервисов**: readiness attendance-service — `/ready` (только своя БД),
  поэтому обновление или сбой events-service не выводит attendance-service из балансировки.
- **Масштабирование**: `kubectl scale`; events-service по умолчанию в 2 репликах.
  Кэш согласован между репликами через счётчик поколений в MongoDB.
- В `/health` каждый сервис возвращает `version` и `instance` (имя пода) — видно,
  какая реплика и какая версия ответила; это же показывает вкладка «Состояние системы».
- **CI** разворачивает систему в кластере **kind**, выполняет smoke-тест через интерфейс,
  масштабирование и rolling update с подсчётом неуспешных запросов (ожидается 0).

## Веб-интерфейс

`frontend/` — статическая страница (HTML/CSS/JS, карта Leaflet + OpenStreetMap) и nginx.

- **Мероприятия**: карта и список, фильтры по категории и датам, сортировка, страницы;
  карточка события со счётчиками и кнопками «Пойду / Интересно / Не пойду».
- **Организатор / admin**: создание (точку можно выбрать щелчком по карте),
  изменение и удаление; ошибки валидации сервера показываются по полям.
- **Мои отметки**, **Пользователи** (только admin), **Состояние системы** — `/health`
  трёх сервисов (версия, под, БД) и кнопки проверки доступа (без токена → 401,
  роль user → 403).
- **Журнал API** внизу страницы: каждый запрос с методом, статусом, `X-Cache`,
  `X-Request-ID`, телом запроса и ответа (пароль и токен скрыты).

## Основные эндпоинты

| Метод | Путь | Доступ |
|---|---|---|
| POST | `/auth/register` | публично |
| POST | `/auth/login` | публично |
| GET | `/auth/me` | любой валидный JWT |
| GET | `/users` | admin |
| GET | `/users/{id}` | внутренний (users-service) |
| GET | `/events`, `/events/{id}` | публично; `?category=&date_from=&date_to=&sort=&page=&limit=` |
| POST / PUT / PATCH / DELETE | `/events`, `/events/{id}` | organizer/admin; чужие события — только admin |
| POST | `/attendance` | любой JWT; своё участие (admin — любое); повтор меняет статус |
| GET | `/attendance/event/{id}` | публично |
| GET | `/attendance/user/{id}` | сам пользователь или admin |
| GET | `/health` (все сервисы), `/ready` (attendance) | публично; `503`, если недоступна зависимость |
| GET | `/metrics` (все сервисы) | метрики Prometheus |

Контракт events-service: [events-service/openapi.yaml](events-service/openapi.yaml).

## Тестирование

```bash
python -m pip install -r users-service/requirements.txt -r events-service/requirements.txt \
  -r attendance-service/requirements.txt -r requirements-dev.txt
python scripts/run_tests.py       # все тесты + отчёт coverage
```

Тесты используют MongoDB в памяти процесса (**mongomock**, `MONGO_URL=mongomock://`):
каждый тест получает чистую базу с теми же индексами, что и в контейнере.
Реальная MongoDB проверяется в CI: `docker compose` + smoke-тест и развёртывание в kind.

| Сервис | Тестов | Покрытие |
|---|---:|---:|
| users-service | 35 | 91% |
| events-service | 54 | 92% |
| attendance-service | 29 | 91% |
| **Итого** | **118** | **≈92%** |

## История работ

## ПР4: аутентификация, авторизация, валидация и ошибки

- **Модель пользователя** (с экзамена — документ MongoDB, `users-service/accounts/store.py`):
  `username`, `email` (уникальные без учёта регистра), `password_hash` (только хэш Argon2),
  `role`, `is_active`, `created_at`.
- **Регистрация**: `POST /auth/register` — валидация логина/email/пароля, проверка
  уникальности, хэширование Argon2. Дубликат возвращает `409 Conflict`.
- **Вход**: `POST /auth/login` — принимает `username` или `email`, при ошибке `401`,
  при успехе возвращает JWT (`access_token`).
- **Защита маршрутов**: JWT Bearer проверяется в events-service и attendance-service
  (`auth.py` каждого сервиса). Изменяющие запросы без валидного токена возвращают `401`.
- **Роли**:
  - `user` — просмотр событий, отметка только своего участия;
  - `organizer` — создание событий и изменение/удаление только своих событий;
  - `admin` — любые события, просмотр пользователей и чужих отметок.
  Аутентификация (`401`) и авторизация (`403`) реализованы отдельно.
- **Единый формат ошибок** для всех сервисов:
  ```json
  {"error": {"code": "Forbidden", "message": "Доступ запрещён", "details": []}}
  ```
  Глобальные обработчики не отдают стектрейсы и приводят к этому формату
  ответы 400/401/403/404/405/409/500.
- **Документация**: [docs/auth.md](docs/auth.md) — модель, JWT, роли, защита;
  [docs/auth-check.md](docs/auth-check.md) — протокол проверки трёх сценариев доступа.

### JWT или сессия

Выбран **JWT** (HS256, срок действия 60 минут, issuer `event-map-users-service`).
Причина: сервисы разделены, и events-service/attendance-service должны проверять
пользователя без обращения к сессионному хранилищу users-service. JWT подписывается
общим секретом `JWT_SECRET`; секрет и issuer задаются переменными окружения.
Ограничение JWT — отзыв токена до
истечения срока не поддерживается (в токене есть `jti`, при необходимости можно
добавить blacklist).

## ПР5: автоматизированные тесты и безопасность API

- **72 теста** на момент ПР5: 28 в users-service (Django `TestCase`/`SimpleTestCase`), 28 в
  events-service и 16 в attendance-service (pytest + Flask test client). В ПР6–ПР7
  добавлены тесты кэша, `/health`, `/metrics` и межсервисного вызова — см. «Тестирование».
- **Покрытие ≈85%** по трём сервисам: users-service — 88%, events-service — 82%,
  attendance-service — 93%. Отчёт и комментарий по слабым местам —
  [docs/testing.md](docs/testing.md).
- **Изоляция тестов** (на момент ПР5): отдельная тестовая БД Django, отдельный
  `test_events.db` с миграциями Alembic, очистка in-memory хранилища. С экзамена —
  MongoDB в памяти процесса (mongomock), чистая база на каждый тест.
- **Проверка безопасности**: чек-лист в [docs/testing.md](docs/testing.md#4-чек-лист-проверки-безопасности-api)
  — запросы к БД через драйвер с параметрами (без склейки строк), отсутствие хэша пароля в ответах, корректные
  401/403, mass assignment, валидация, stack trace.
- **Найдено и исправлено**: на `/auth/login` и `/auth/register` не было
  ограничения частоты запросов. Добавлен in-memory rate limiter
  (`accounts/ratelimit.py`, 10 запросов за 60 секунд на IP, `429` + `Retry-After`).
  Дополнительно тесты выявили и закрыли дефект: после `PATCH`/`PUT` категория
  события возвращалась старая.
- Подробно: [docs/testing.md](docs/testing.md).

## ПР6: кэширование списка мероприятий

**Выбран вариант Б — кэширование.** Карта запрашивает `GET /events` при каждом открытии,
сдвиге и смене фильтра, а события меняются редко: чтений на порядки больше, чем записей.
Кэш с коротким TTL снимает с БД самый частый и самый дорогой запрос (подсчёт +
сортировка + страница), а сброс при изменении события не даёт показать устаревшие время
или место проведения.

- `events-service/cache.py` — потокобезопасный TTL-кэш в памяти процесса
  (`EVENTS_CACHE_TTL_SECONDS=60`). Кэшируются `GET /events` (ключ — параметры
  страницы и фильтров) и `GET /events/{id}`.
- Статус в заголовке ответа `X-Cache: MISS | HIT | STALE | BYPASS`; на `HIT` запросов к БД
  нет (метрика `db_queries_total` не растёт).
- **Инвалидация:** `POST`/`PUT`/`PATCH`/`DELETE` после записи сбрасывают все списки и
  карточку изменённого события. В Kubernetes у каждой реплики свой кэш, поэтому
  запись ещё увеличивает счётчик «поколения» в MongoDB (`cache_state`), и остальные
  реплики, увидев новое поколение, очищают свой кэш (`services.sync_cache_with_replicas`).
- **Ошибочный путь:** при недоступной БД — `503 ServiceUnavailable` без падения и
  зависания (тайм-аут подключения 3 с); если в кэше есть просроченная копия
  (до `EVENTS_CACHE_STALE_SECONDS=300`), она отдаётся с `X-Cache: STALE`.
- **Логи:** `cache.hit`, `cache.miss`, `cache.set`, `cache.invalidate`, `db.query`,
  `db.unavailable`, `cache.stale`.
- Протокол проверки обоих путей и фрагмент логов — [docs/async-scenario.md](docs/async-scenario.md).

## ПР7: контейнеризация, развёртывание и наблюдаемость

- **Dockerfile** у каждого сервиса: `python:3.12-slim`, зависимости отдельным слоем,
  непривилегированный пользователь (UID 10001), запуск через **gunicorn**.
- **Секреты** — только в `.env` (в `.gitignore`); шаблон [.env.example](.env.example).
  Без `.env` compose не стартует (`${VAR:?…}`).
- **Подготовка БД при развёртывании** — `docker-entrypoint.sh` (до экзамена —
  `alembic upgrade head` / `manage.py migrate`, теперь — `init_db`).
- **/health** проверяет зависимости; при сбое — `503` и описание в `checks`.
- **Наблюдаемость**: JSON-логи (время, уровень, сервис, `request_id`), заголовок
  `X-Request-ID`, `GET /metrics` в формате Prometheus.
- Протокол проверки ПР7 (на PostgreSQL, до экзамена) — [docs/deploy-check.md](docs/deploy-check.md).

## СРС №1 и СРС №2

- СРС1: [docs/srs1/](docs/srs1/) — презентация, PDF, анализ угроз [docs/security.md](docs/security.md).
- СРС2: `bash scripts/seed_demo.sh` — демо-данные; `bash scripts/demo_protocol.sh` —
  пробный прогон демонстрации с чистого состояния, результат —
  [docs/demo-protocol.md](docs/demo-protocol.md).

## Экзамен: что изменилось после СРС2

| Требование методички | Было | Стало |
|---|---|---|
| База данных MongoDB | PostgreSQL / SQLite, Alembic | MongoDB 7, валидаторы `$jsonSchema`, индексы, база и учётка на сервис |
| Развёртывание в Kubernetes | Docker Compose | `k8s/` + `scripts/k8s_deploy.sh`, rolling update, масштабирование, CI в kind |
| Демонстрация | HTTP-запросы | веб-интерфейс + журнал API |
| Хранение отметок | память процесса (терялись при перезапуске) | коллекция `attendance`, повторная отметка не дублируется |

## Структура репозитория

```
event-map-app/                ← корень репозитория
├── .github/workflows/ci.yml  ← CI: lint → tests → docker compose → Kubernetes (kind)
└── event-map-app/            ← проект
    ├── docker-compose.yml    ← mongo + 3 сервиса + frontend
    ├── .env.example          ← переменные без значений
    ├── docker/mongo/         ← init-users.js: учётная запись на сервис
    ├── k8s/                  ← манифесты Kubernetes, kind-config.yaml
    ├── frontend/             ← веб-интерфейс (html/) + nginx (default.conf.template)
    ├── scripts/              ← run_tests.py, smoke_test.sh, seed_demo.sh,
    │                           k8s_deploy.sh, k8s_demo.sh, demo_protocol.sh
    ├── docs/                 ← требования, отчёты ПР, протоколы
    ├── users-service/        ← Django: accounts/store.py (MongoDB), views, auth, ratelimit
    ├── events-service/       ← Flask: database.py, repository/, services.py, cache.py, init_db.py
    └── attendance-service/   ← Flask: store.py (MongoDB), events_client.py
```
