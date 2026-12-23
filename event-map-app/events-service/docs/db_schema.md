# Модель данных MongoDB

С экзамена данные всех сервисов хранятся в **MongoDB 7**. У каждого сервиса своя
база и своя учётная запись (`docker/mongo/init-users.js`): сервис видит только
свою базу (роли `readWrite` и `dbAdmin` на ней).

| Сервис | База | Учётная запись | Коллекции |
|---|---|---|---|
| users-service | `users_db` | `users_app` | `users` |
| events-service | `events_db` | `events_app` | `events`, `categories`, `cache_state` |
| attendance-service | `attendance_db` | `attendance_app` | `attendance` |

Связи между сервисами — по идентификатору (`organizer_id` → `users._id`,
`attendance.event_id` → `events._id`) без внешних ключей: базы разных сервисов
независимы. Существование события attendance-service проверяет через API
events-service.

## events_db.events

```json
{
  "_id": "6f1c…-uuid",
  "title": "Джаз-вечер в парке Горького",
  "description": "Открытый концерт городских джаз-бэндов",
  "location": { "type": "Point", "coordinates": [76.9653, 43.2602] },
  "starts_at": ISODate("2026-12-05T13:00:00Z"),
  "category": { "id": "b2e…-uuid", "name": "concert" },
  "organizer_id": "uuid пользователя из users_db",
  "created_at": ISODate("…"),
  "updated_at": ISODate("…")
}
```

- **Встраивание категории.** Имя категории хранится в документе события: список и
  фильтр по категории — один запрос к одной коллекции. Категории меняются редко,
  поэтому дублирование имени дешевле, чем `$lookup` на каждый запрос.
- **GeoJSON.** Координаты хранятся как точка `[долгота, широта]` — формат индекса
  `2dsphere` (поиск «рядом со мной» без изменения схемы). API по-прежнему отдаёт
  `lat` и `lng` (формат ПР2 не изменился).
- **Даты** — тип `Date` (UTC), сортировка и фильтр `date_from`/`date_to` по индексу.

Индексы:

| Имя | Поля | Назначение |
|---|---|---|
| `ix_starts_at` | `starts_at`, `_id` | список по умолчанию, стабильная пагинация |
| `ix_category_starts_at` | `category.name`, `starts_at` | фильтр по категории + сортировка |
| `ix_organizer` | `organizer_id` | события организатора |
| `ix_created_at` | `created_at` (убыв.) | сортировка «новые» |
| `ix_location_geo` | `location` (2dsphere) | геозапросы |

## events_db.categories

`{ "_id", "name", "slug", "created_at" }`, уникальные индексы по `name` и `slug`.
Наполняется при старте (`init_db.py`): concert, lecture, exhibition, meetup, workshop.

## events_db.cache_state

`{ "_id": "events", "generation": 42 }` — счётчик «поколения» кэша. Каждая запись
события увеличивает его; реплики events-service сверяют своё поколение и при
расхождении очищают локальный кэш (согласование кэша в Kubernetes).

## Валидатор `$jsonSchema`

MongoDB не требует схемы, поэтому структура закреплена на стороне базы:
у коллекций `events`, `categories`, `users`, `attendance` задан валидатор
`$jsonSchema` с `validationLevel: strict` (`database.py`, `accounts/store.py`,
`attendance-service/store.py`). Примеры отклоняемых документов: широта вне
[-90, 90], заголовок короче 2 символов, роль не из списка
`user / organizer / admin`, `password_hash` не начинается с `argon2$`.
Проверка — шаг 14 в `scripts/demo_protocol.sh`.

## Атомарность

Каждая операция записи затрагивает один документ; в MongoDB запись одного
документа атомарна, поэтому транзакции не нужны. Гонки закрываются уникальными
индексами: два одновременных запроса не создадут двух пользователей с одним
логином (`DuplicateKeyError` → `409`) и двух отметок одного пользователя на одно
событие (повторная отметка — `upsert`, меняет статус).

## Подготовка схемы (аналог миграций)

`python init_db.py` (events) и `python manage.py init_db` (users) создают коллекции,
валидаторы и индексы. Операции идемпотентны и выполняются в `docker-entrypoint.sh`
при каждом старте контейнера; attendance-service готовит свою коллекцию при старте
процесса.
