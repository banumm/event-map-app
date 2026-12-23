// Первичная настройка MongoDB (выполняется один раз — при пустом томе данных).
//
// Принцип наименьших привилегий: у каждого сервиса своя база и своя учётная
// запись, которая видит только эту базу. Сервис не может прочитать или
// испортить данные соседа даже при утечке его пароля.
//   users-service      → users_app      → users_db
//   events-service     → events_app     → events_db
//   attendance-service → attendance_app → attendance_db
// readWrite — чтение и запись документов; dbAdmin — создание коллекций,
// индексов и валидаторов $jsonSchema в СВОЕЙ базе (ensure_schema при старте).
//
// Пароли приходят из переменных окружения контейнера (docker compose — из .env,
// Kubernetes — из Secret). В репозитории паролей нет.

const accounts = [
  ["users_db", "users_app", process.env.USERS_DB_PASSWORD],
  ["events_db", "events_app", process.env.EVENTS_DB_PASSWORD],
  ["attendance_db", "attendance_app", process.env.ATTENDANCE_DB_PASSWORD],
];

for (const [dbName, user, pwd] of accounts) {
  if (!pwd) {
    throw new Error(`Не задан пароль для ${user} (переменная окружения)`);
  }
  const target = db.getSiblingDB(dbName);
  if (target.getUser(user)) {
    print(`init-users: ${user} уже существует`);
    continue;
  }
  target.createUser({
    user,
    pwd,
    roles: [{ role: "readWrite", db: dbName }, { role: "dbAdmin", db: dbName }],
  });
  print(`init-users: создан ${user} (readWrite, dbAdmin на ${dbName})`);
}
