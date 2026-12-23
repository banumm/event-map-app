## docker compose ps
```
NAME                             IMAGE                                COMMAND                  SERVICE              CREATED          STATUS                           PORTS
event-map-attendance-service-1   event-map/attendance-service:6.0.0   "sh -c 'exec gunicor…"   attendance-service   48 seconds ago   Up 36 seconds (healthy)          0.0.0.0:5002->5002/tcp, [::]:5002->5002/tcp
event-map-events-service-1       event-map/events-service:6.0.0       "./docker-entrypoint…"   events-service       48 seconds ago   Up 42 seconds (healthy)          0.0.0.0:5001->5001/tcp, [::]:5001->5001/tcp
event-map-frontend-1             event-map/frontend:6.0.0             "/docker-entrypoint.…"   frontend             48 seconds ago   Up 31 seconds (healthy)          80/tcp, 0.0.0.0:8090->8080/tcp, [::]:8090->8080/tcp
event-map-mongo-1                mongo:7.0                            "docker-entrypoint.s…"   mongo                54 seconds ago   Up 1 second (health: starting)   27017/tcp
event-map-users-service-1        event-map/users-service:6.0.0        "./docker-entrypoint…"   users-service        48 seconds ago   Up 42 seconds (healthy)          0.0.0.0:8000->8000/tcp, [::]:8000->8000/tcp
```
## scripts/smoke_test.sh --db-down
```
== 1. Health и метрики
  [OK]   users-service /health                                   200 
  [OK]   events-service /health (БД доступна)          200 
  [OK]   attendance-service /health (events доступен)    200 
  [OK]   events-service /metrics                                 200 
  [OK]   frontend (nginx) /healthz                               200 
  [OK]   веб-интерфейс отдаёт index.html       200 
  [OK]   прокси интерфейса → events-service    200 MISS
  [OK]   внутренний /users/{id} закрыт снаружи → 404 404 
== 2. Аутентификация (ПР4)
  [OK]   регистрация организатора         201 
  [OK]   повторная регистрация → 409       409 
  [OK]   регистрация пользователя         201 
  [OK]   вход организатора (JWT)                 200 
  [OK]   вход пользователя (JWT)                 200 
  [OK]   неверный пароль → 401                   401 
== 3. CRUD событий и роли (ПР2, ПР4)
  [OK]   создание без токена → 401            401 
  [OK]   создание ролью user → 403                403 
  [OK]   невалидные данные → 400               400 
  [OK]   создание организатором → 201     201 
== 4. Кэш (ПР6)
  [OK]   GET /events — первый запрос               200 MISS
  [OK]   GET /events — повтор в пределах TTL    200 HIT
  [OK]   GET /events/{id} — первый запрос          200 MISS
  [OK]   GET /events/{id} — повтор                       200 HIT
  [OK]   PATCH события → 200                            200 
  [OK]   после PATCH кэш сброшен                  200 MISS
  [OK]   в ответе новое название
  [OK]   список после PATCH                           200 MISS
== 5. Attendance → events-service
  [OK]   отметка на существующее событие → 201 201 
  [OK]   отметка на несуществующее событие → 404 404 
  [OK]   счётчик участников                     200 
== 6. Отказ базы данных
  [OK]   events-service /health при остановленной БД → 503 503 
  [OK]   users-service /health при остановленной БД → 503 503 
  [OK]   закэшированный список отдаётся без БД 200 HIT
  [OK]   незакэшированный запрос → 503, без падения 503 
  [OK]   events-service /health после запуска БД → 200 200 
== 7. Удаление
  [OK]   DELETE → 204                                          204 
  [OK]   после удаления → 404                     404 

Итог: пройдено 36, ошибок 0
```
## events-service: события кэша и БД (ПР6)
```
{"level": "INFO", "service": "events-service", "event": "db.ready", "backend": "mongodb", "url": "mongodb://mongo:27017/events_db?authSource=events_db db=events_db", "collections": ["categories", "events"], "event_indexes": ["_id_", "ix_category_starts_at", "ix_created_at", "ix_location_geo", "ix_organizer", "ix_starts_at"]}
{"ts": "2026-12-23T15:09:35.849+00:00", "level": "INFO", "service": "events-service", "logger": "events-service", "msg": "database connected", "event": "db.connected", "backend": "mongodb", "url": "mongodb://mongo:27017/events_db?authSource=events_db db=events_db"}
{"ts": "2026-12-23T15:09:35.856+00:00", "level": "INFO", "service": "events-service", "logger": "events-service", "msg": "categories seeded", "event": "db.seeded"}
{"ts": "2026-12-23T15:09:55.890+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache miss", "request_id": "4e7afa6228930b77b2dba5f16c463911", "event": "cache.miss", "key": "events:list:page=1&limit=1&category=&from=&to=&sort=starts_at", "reason": "absent"}
{"ts": "2026-12-23T15:09:55.891+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.service", "msg": "events loaded from database", "request_id": "4e7afa6228930b77b2dba5f16c463911", "event": "db.query", "operation": "events.list", "rows": 0}
{"ts": "2026-12-23T15:09:55.891+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache set", "request_id": "4e7afa6228930b77b2dba5f16c463911", "event": "cache.set", "key": "events:list:page=1&limit=1&category=&from=&to=&sort=starts_at", "ttl_s": 60.0}
{"ts": "2026-12-23T15:09:56.495+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache invalidate", "request_id": "smoke-1798038595", "event": "cache.invalidate", "removed": 1, "prefix": "events:list:", "keys": ["events:item:34c60e71-145d-44b9-ad49-b1688cbb1cd5"], "reason": "event created"}
{"ts": "2026-12-23T15:09:56.517+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache miss", "request_id": "smoke-1798038595", "event": "cache.miss", "key": "events:list:page=1&limit=50&category=&from=&to=&sort=starts_at", "reason": "absent"}
{"ts": "2026-12-23T15:09:56.518+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.service", "msg": "events loaded from database", "request_id": "smoke-1798038595", "event": "db.query", "operation": "events.list", "rows": 1}
{"ts": "2026-12-23T15:09:56.518+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache set", "request_id": "smoke-1798038595", "event": "cache.set", "key": "events:list:page=1&limit=50&category=&from=&to=&sort=starts_at", "ttl_s": 60.0}
{"ts": "2026-12-23T15:09:56.530+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache hit", "request_id": "smoke-1798038595", "event": "cache.hit", "key": "events:list:page=1&limit=50&category=&from=&to=&sort=starts_at", "ttl_left_s": 60.0}
{"ts": "2026-12-23T15:09:56.543+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache miss", "request_id": "smoke-1798038595", "event": "cache.miss", "key": "events:item:34c60e71-145d-44b9-ad49-b1688cbb1cd5", "reason": "absent"}
{"ts": "2026-12-23T15:09:56.544+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache set", "request_id": "smoke-1798038595", "event": "cache.set", "key": "events:item:34c60e71-145d-44b9-ad49-b1688cbb1cd5", "ttl_s": 60.0}
{"ts": "2026-12-23T15:09:56.556+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache hit", "request_id": "smoke-1798038595", "event": "cache.hit", "key": "events:item:34c60e71-145d-44b9-ad49-b1688cbb1cd5", "ttl_left_s": 60.0}
{"ts": "2026-12-23T15:09:56.572+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache invalidate", "request_id": "smoke-1798038595", "event": "cache.invalidate", "removed": 2, "prefix": "events:list:", "keys": ["events:item:34c60e71-145d-44b9-ad49-b1688cbb1cd5"], "reason": "event updated"}
{"ts": "2026-12-23T15:09:56.591+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache miss", "request_id": "smoke-1798038595", "event": "cache.miss", "key": "events:item:34c60e71-145d-44b9-ad49-b1688cbb1cd5", "reason": "absent"}
{"ts": "2026-12-23T15:09:56.592+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache set", "request_id": "smoke-1798038595", "event": "cache.set", "key": "events:item:34c60e71-145d-44b9-ad49-b1688cbb1cd5", "ttl_s": 60.0}
{"ts": "2026-12-23T15:09:56.610+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache miss", "request_id": "smoke-1798038595", "event": "cache.miss", "key": "events:list:page=1&limit=50&category=&from=&to=&sort=starts_at", "reason": "absent"}
{"ts": "2026-12-23T15:09:56.611+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.service", "msg": "events loaded from database", "request_id": "smoke-1798038595", "event": "db.query", "operation": "events.list", "rows": 1}
{"ts": "2026-12-23T15:09:56.611+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache set", "request_id": "smoke-1798038595", "event": "cache.set", "key": "events:list:page=1&limit=50&category=&from=&to=&sort=starts_at", "ttl_s": 60.0}
{"ts": "2026-12-23T15:09:56.627+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache hit", "request_id": "smoke-1798038595", "event": "cache.hit", "key": "events:item:34c60e71-145d-44b9-ad49-b1688cbb1cd5", "ttl_left_s": 60.0}
{"ts": "2026-12-23T15:09:56.644+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache miss", "request_id": "smoke-1798038595", "event": "cache.miss", "key": "events:item:00000000-0000-0000-0000-000000000000", "reason": "absent"}
{"ts": "2026-12-23T15:09:56.672+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache hit", "request_id": "smoke-1798038595", "event": "cache.hit", "key": "events:list:page=1&limit=50&category=&from=&to=&sort=starts_at", "ttl_left_s": 59.9}
{"ts": "2026-12-23T15:10:08.446+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache hit", "request_id": "smoke-1798038595", "event": "cache.hit", "key": "events:list:page=1&limit=50&category=&from=&to=&sort=starts_at", "ttl_left_s": 48.2}
{"ts": "2026-12-23T15:10:11.506+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache miss", "request_id": "smoke-1798038595", "event": "cache.miss", "key": "events:list:page=1&limit=7&category=&from=&to=&sort=starts_at", "reason": "absent"}
{"ts": "2026-12-23T15:10:14.556+00:00", "level": "ERROR", "service": "events-service", "logger": "events-service.service", "msg": "database unavailable", "request_id": "smoke-1798038595", "event": "db.unavailable", "operation": "events.list", "error": "mongo:27017: [Errno -3] Temporary failure in name resolution (configured timeouts: socketTimeoutMS: 3000.0ms, connectTimeoutMS: 3000.0ms), Timeout: 3.0s, Topology Description: <TopologyDescription id: 6b2be42f28f22959897bc9ab, topology_type: Single, servers: [<ServerDescription ('mongo', 27017) serv"}
{"ts": "2026-12-23T15:10:16.095+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache invalidate", "request_id": "smoke-1798038595", "event": "cache.invalidate", "removed": 2, "prefix": "events:list:", "keys": ["events:item:34c60e71-145d-44b9-ad49-b1688cbb1cd5"], "reason": "event deleted"}
{"ts": "2026-12-23T15:10:16.111+00:00", "level": "INFO", "service": "events-service", "logger": "events-service.cache", "msg": "cache miss", "request_id": "smoke-1798038595", "event": "cache.miss", "key": "events:item:34c60e71-145d-44b9-ad49-b1688cbb1cd5", "reason": "absent"}
```
## attendance-service → events-service
```
{"ts": "2026-12-23T15:09:56.628+00:00", "level": "INFO", "service": "attendance-service", "logger": "attendance-service.events-client", "msg": "events-service call", "request_id": "smoke-1798038595", "event": "events_service.call", "event_id": "34c60e71-145d-44b9-ad49-b1688cbb1cd5", "status": 200, "attempt": 1, "duration_ms": 1.9}
{"ts": "2026-12-23T15:09:56.630+00:00", "level": "INFO", "service": "attendance-service", "logger": "attendance-service", "msg": "attendance marked", "request_id": "smoke-1798038595", "event": "attendance.created", "event_id": "34c60e71-145d-44b9-ad49-b1688cbb1cd5", "user_id": "8e2a839f-bd62-4665-8147-d5e728804469", "status": "going"}
{"ts": "2026-12-23T15:09:56.645+00:00", "level": "INFO", "service": "attendance-service", "logger": "attendance-service.events-client", "msg": "events-service call", "request_id": "smoke-1798038595", "event": "events_service.call", "event_id": "00000000-0000-0000-0000-000000000000", "status": 404, "attempt": 1, "duration_ms": 2.4}
```
