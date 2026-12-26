# Фитнес-клуб

Курсовой проект по дисциплине «Базы данных». Информационная система для одного фитнес-клуба: клиенты покупают абонементы и записываются на групповые занятия, администратор управляет тарифами, тренерами, залами и расписанием, получает отчёты по работе клуба.

Стек: PostgreSQL 17, Python 3.12, FastAPI, SQLAlchemy 2.0 Async, asyncpg, Alembic, Pydantic, pytest, Docker Compose.

## Запуск

Команды выполняются из корня репозитория в WSL/Linux. Необходимы Docker и Docker Compose.

```bash
cp -n .env.example .env
```

В `.env` задайте разные пароли `POSTGRES_PASSWORD`, `APP_DB_PASSWORD` и `MIGRATOR_DB_PASSWORD` (используйте символы, допустимые в URL без экранирования). Замените `JWT_SECRET_KEY` случайным ключом не короче 32 байт. Например:

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
```

Запустите базу, примените миграции от роли мигратора и запустите API:

```bash
docker compose up -d --wait db
(
  set -a; . ./.env; set +a
  docker compose run --rm --build --no-deps \
    -e "DATABASE_URL=postgresql+asyncpg://fitness_migrator:${MIGRATOR_DB_PASSWORD}@db:5432/${POSTGRES_DB}" \
    api alembic upgrade head
)
docker compose up -d --build api
docker compose ps
```

- Swagger: http://localhost:8000/docs
- OpenAPI: http://localhost:8000/openapi.json
- Проверка API: `curl http://localhost:8000/health`
- Проверка БД: `curl http://localhost:8000/health/db` — в ответе должны быть `status: ok` и `database_user: fitness_app`.

При стандартной конфигурации PostgreSQL доступен с хоста на порту 5433. API работает под отдельной ролью `fitness_app`. Миграции выполняет `fitness_migrator`, а `fitness_admin` используется для администрирования и загрузки демонстрационных данных. Пароли в Git не хранятся.

Ревизия миграций в этой версии: `1793a960829d`. Проверить текущую ревизию можно той же командой с `alembic current` вместо `alembic upgrade head`.

### Первый администратор

В пустой рабочей базе создайте администратора:

```bash
(
  set -a; . ./.env; set +a
  docker compose run --rm --no-deps \
    -e "DATABASE_URL=postgresql+asyncpg://fitness_migrator:${MIGRATOR_DB_PASSWORD}@db:5432/${POSTGRES_DB}" \
    api python -m app.commands.create_admin --full-name "Администратор" --email admin@example.com
)
```

Команда интерактивно запрашивает пароль дважды. Для входа используется обычная авторизация в Swagger.

## Демонстрационные данные

Для защиты удобно использовать отдельную базу, не затрагивающую рабочие данные. Создайте копию настроек:

```bash
cp -n .env.example .env.demo
```

В `.env.demo` установите собственные пароли и JWT-ключ, `POSTGRES_DB=fitness_demo`, `POSTGRES_USER=fitness_admin`, `POSTGRES_PORT=5435`, `API_PORT=8001`. В отличие от рабочего запуска, здесь используется отдельный проект Compose и отдельный том.

```bash
demo() { docker compose -p fitness-demo --env-file .env.demo "$@"; }
demo up -d --wait db
(
  set -a; . ./.env.demo; set +a
  demo run --rm --build --no-deps \
    -e "DATABASE_URL=postgresql+asyncpg://fitness_migrator:${MIGRATOR_DB_PASSWORD}@db:5432/fitness_demo" \
    api alembic upgrade head
)
demo up -d --build api
demo exec -T db psql -X -U fitness_admin -d fitness_demo -v ON_ERROR_STOP=1 < scripts/seed_analytics_demo.sql
demo exec -T db psql -X -U fitness_admin -d fitness_demo -v ON_ERROR_STOP=1 < scripts/seed_attendance_demo.sql
demo exec -T db psql -X -U fitness_admin -d fitness_demo -v ON_ERROR_STOP=1 < scripts/check_analytics_demo.sql
demo exec -T db psql -X -U fitness_admin -d fitness_demo -v ON_ERROR_STOP=1 < scripts/check_attendance_demo.sql
```

Swagger демо: http://localhost:8001/docs.

| Учётная запись | Email |
|---|---|
| Администратор | `c-demo-admin@example.com` |
| Клиент | `c-demo-client-1@example.com` |
| Тренер | `c-demo-trainer@example.com` |

Пароль этих учётных записей — `DemoFitness123!`, только для изолированной локальной демонстрации. В демо есть покупки, возврат, заморозка, история цен, расписание, бронирования, посещения и неявки. Проверочные скрипты рассчитаны на исходные данные до ручных изменений. Контрольный набор небольшой и предназначен для проверки известных результатов, а не для нагрузочного тестирования.

Для исследования производительности используется отдельная база `fitness_perf_demo`. Порядок запуска и результаты измерений приведены в [отчёте по производительности](docs/analytics_performance.md).

## Модель данных

В предметной области 14 взаимосвязанных таблиц. Отдельно используются журнал аудита и служебные объекты аналитики. Структура таблиц, связи, функциональные зависимости и правила приведены в [описании модели](docs/database/model.md). Диаграмма — [ER_diagram.png](docs/database/ER_diagram.png), определения таблиц и индексов — [schema.sql](docs/database/schema.sql). Полная структура БД создаётся миграциями.

Основные правила:

- Клиент может иметь несколько абонементов в истории, но не два действующих одновременно. Параметры тарифа фиксируются при покупке.
- Бронирование резервирует место и одно доступное посещение; остаток уменьшается при учёте посещения или неявки, а не при записи.
- Нельзя записаться по чужому, замороженному или просроченному абонементу, на пересекающиеся занятия либо при отсутствии мест.
- Клиент может отменить запись не позднее чем за два часа до занятия. Отмена занятия клубом освобождает все действующие брони без списания.
- Занятия одного тренера или в одном зале не пересекаются; специализация тренера должна соответствовать виду занятия.
- Неиспользованный абонемент без действующих броней может быть возвращён. Заморозки ограничены купленным лимитом.

## REST API

Все бизнес-маршруты начинаются с `/api/v1`. Регистрация — `POST /auth/register` (имя, email, пароль), вход — `POST /auth/login` (форма: `username` — email, `password` — пароль). В Swagger можно использовать кнопку Authorize. Доступ определяется ролью и активностью аккаунта.

| Раздел | Основные маршруты |
|---|---|
| Пользователи | `GET /users/me`, `GET /users`, `POST /users/trainers` |
| Тарифы | `GET /membership-plans`, `POST /membership-plans`, `PATCH /membership-plans/{plan_id}` |
| Абонементы | `POST /memberships/purchase`, `GET /memberships/me`, `POST /memberships/{membership_id}/freeze`, `POST /memberships/{membership_id}/refund` |
| Платежи | `GET /payments/me`, `GET /payments/{payment_id}` |
| Справочники | `/rooms`, `/class-types`, `/trainers`, `/trainers/{trainer_id}/specializations` |
| Расписание | `GET /class-sessions`, `POST /class-sessions`, `PATCH /class-sessions/{session_id}`, `POST /class-sessions/{session_id}/cancel` |
| Бронирования | `POST /class-bookings`, `GET /class-bookings/me`, `POST /class-bookings/{booking_id}/cancel` |
| Учёт посещений | `GET /memberships/{membership_id}/balance`, `GET /memberships/{membership_id}/usage`, `POST /membership-usage/{usage_id}/compensate` |
| Аналитика | `/analytics/finance/summary`, `/analytics/attendance/summary`, `/analytics/bookings/summary` и другие отчёты |

Полный список запросов, параметры, права и схемы ответов доступны в Swagger. Списки основных сущностей поддерживают пагинацию (`limit`, `offset`), в соответствующих маршрутах есть фильтры и сортировка.

### Сценарий 1. Покупка абонемента

1. Администратор создаёт тариф через `POST /membership-plans` или выбирает существующий.
2. Новый клиент регистрируется и авторизуется.
3. Клиент отправляет `POST /memberships/purchase` с телом `{"plan_id": 1, "payment_method": "card"}`. Подставьте ID активного тарифа.
4. Проверить ответ `201`, свой абонемент и платёж через `GET /memberships/me` и `GET /payments/me`.

Оплата моделируется системой, подключения к платёжной организации нет. При повторной покупке при действующем абонементе ожидается конфликт (409).

### Сценарий 2. Расписание и бронирование

Администратор создаёт зал, вид занятия, аккаунт и профиль тренера, добавляет специализацию. Затем через `POST /class-sessions` создаёт будущее занятие в подходящем зале. Его ID клиент передаёт в `POST /class-bookings`:

```json
{"session_id": "UUID_занятия"}
```

Абонемент определяется сервером автоматически. Посмотреть бронь можно через `GET /class-bookings/me`, а доступный остаток — через `GET /memberships/{membership_id}/balance`. После отмены через `POST /class-bookings/{booking_id}/cancel` резерв освобождается. Для демонстрации отмены выбирайте занятие, до которого больше двух часов.

### Сценарий 3. Заморозка и возврат

Клиент с действующим абонементом и доступным лимитом заморозки отправляет `POST /memberships/{membership_id}/freeze` с телом `{"days_count": 3}`. Сервер добавляет период заморозки и продлевает срок абонемента. Запись на занятие во время заморозки отклоняется. Администратор может вернуть неиспользованный абонемент без действующих броней через `POST /memberships/{membership_id}/refund`.

Для отдельной демонстрации посещения используются функции PostgreSQL. В текущей версии REST-маршруты регистрации посещения и установки неявки отсутствуют; доступно чтение остатка, журнала и компенсация. Подробности — в [SQL-сценариях](docs/sql_scenarios.md).

## SQL и проверка работы

- [SQL-сценарии](docs/sql_scenarios.md) — отчёты, серверные функции, транзакции и проверка конкурентного доступа в двух терминалах.
- [sql_reports.sql](docs/sql_reports.sql) — восемь запросов к демонстрационной БД.
- [sql_transactions.sql](docs/sql_transactions.sql) — покупка, возврат и откат.
- [analytics_performance.md](docs/analytics_performance.md) — сравнение до и после оптимизации на 108 062 записях, планы выполнения и порядок воспроизведения.

Из корня репозитория после загрузки демо:

```bash
demo exec -T db psql -X -U fitness_admin -d fitness_demo -v ON_ERROR_STOP=1 < docs/sql_reports.sql
demo exec -T db psql -X -U fitness_admin -d fitness_demo -v ON_ERROR_STOP=1 < scripts/audit_database.sql
```

Тестирование выполняется в отдельной БД:

```bash
cp -n .env.test.example .env.test
# Укажите отдельные пароли в .env.test, совместимые с URL.
docker compose --env-file .env.test -f compose.test.yaml up -d --wait test_db
docker compose --env-file .env.test -f compose.test.yaml run --build --rm test_runner alembic upgrade head
docker compose --env-file .env.test -f compose.test.yaml run --rm test_runner
```

Тесты проверяют в том числе авторизацию, CRUD, жизненный цикл абонемента, учёт посещений, транзакции покупки и возврата, конкурентные операции и аналитику на контрольных данных. Результат зависит от фактического запуска тестов.

## Структура проекта

| Каталог | Назначение |
|---|---|
| `app/routers`, `app/schemas` | HTTP API и форматы данных |
| `app/services` | Бизнес-операции |
| `app/repositories`, `app/models` | Запросы к БД и ORM-модели |
| `app/db`, `app/core` | Подключение к БД, транзакции, настройки |
| `app/dependencies`, `app/exceptions` | Авторизация, зависимости и ошибки |
| `migrations` | Изменения схемы, функции, представления и права PostgreSQL |
| `docs`, `scripts` | Модель, SQL-сценарии, демонстрационные данные и проверочные запросы |
| `tests` | Автоматические тесты |

Запрос проходит от обработчика FastAPI к сервису, затем через Unit of Work и репозиторий к PostgreSQL. Критические изменения выполняются в одной транзакции; функции PostgreSQL защищают финансовые и учётные операции. Сервис завершает транзакцию после успешной операции, при ошибке выполняется откат.

## Участие в разработке

- Разработчик A: аккаунты, авторизация, тарифы, абонементы, заморозки, платежи и возвраты.
- Разработчик B: тренеры, специализации, залы, виды занятий, расписание, бронирования и интеграция учёта посещений.
- Разработчик C: аналитика, серверные функции, оптимизация и интеграционные проверки.

## Остановка

`docker compose down` останавливает рабочий проект с сохранением данных. Для демо используйте `demo down`. Не добавляйте `-v`, если данные нужно сохранить.
