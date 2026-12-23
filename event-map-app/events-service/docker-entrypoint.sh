#!/bin/sh
# Подготовка MongoDB (коллекции, валидатор $jsonSchema, индексы) при старте контейнера.
# БД может ещё подниматься — несколько попыток с паузой, затем выход с ошибкой.
set -e

attempts="${MIGRATION_ATTEMPTS:-10}"
i=1
until python init_db.py; do
  if [ "$i" -ge "$attempts" ]; then
    echo '{"level":"ERROR","service":"events-service","event":"db.init_failed"}'
    exit 1
  fi
  echo "{\"level\":\"WARNING\",\"service\":\"events-service\",\"event\":\"db.init_retry\",\"attempt\":$i}"
  i=$((i + 1))
  sleep 2
done

exec "$@"
