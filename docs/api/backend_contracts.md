# Контракты backend Fitness Management Service

Срез исходников от 27.11.2026. Ветка `feature/membership-lifecycle`, commit `52306e66b797ed85674c345c4b498250393dd8ed`. На момент начала аудита рабочее дерево было чистым. Источник фактических контрактов — код и сгенерированный OpenAPI. Источник ожидаемого поведения — [утверждённые бизнес-правила](../database/fitness_rules_v1_audited.md), [DDL проекта](../database/fitness_schema_v1_audited.sql) и [аудит исходной модели](../database/AUDIT_REPORT.md).

Зафиксировано **26 HTTP-операций**, **50 методов шести репозиториев**, **25 методов пяти сервисов**, **28 Pydantic-схем проекта**. Конструкторы и закрытые методы в подсчёт не включены. Встроенные служебные страницы FastAPI `/docs`, `/redoc`, `/openapi.json` и `/docs/oauth2-redirect` не входят в эти 26. Задание для независимой проверки — [этап 5C.0](../tasks/stage_5c_0_testing.md).

## 1. Архитектура

| Слой | Контракт |
|---|---|
| [Запуск приложения](../../app/main.py) | FastAPI включает шесть объектов APIRouter под `/api/v1`. Два health-маршрута регистрируются прямо на приложении без префикса. Lifespan освобождает engine при завершении. |
| [Роутеры](../../app/routers/) | HTTP-ввод и Pydantic, авторизация через Depends, вызов сервиса, преобразование известных исключений в HTTPException. Глобального обработчика доменных ошибок нет. |
| [Зависимости](../../app/dependencies/) | `get_uow_factory` возвращает фабрику `lambda: UnitOfWork(session_factory)`. `get_user_service`, `get_auth_service`, `get_membership_plan_service`, `get_membership_service`, `get_payment_service` строят сервисы с этой фабрикой. `get_current_user` и `require_roles` образуют цепочку Depends. FastAPI кеширует общую зависимость в пределах запроса. |
| [Сервисы](../../app/services/) | Координируют сценарий и UoW. Применяют проверки бизнес-операций Python и преобразуют только известные SQLSTATE и ограничения. Auth и User работают через UserRepository. План, покупка и жизненный цикл используют дополнительные репозитории в той же сессии. |
| [БД и Unit of Work](../../app/db/) | `create_async_engine(..., pool_pre_ping=True)` и `async_sessionmaker(..., expire_on_commit=False, autoflush=False)`. Каждый вход в UoW получает новую AsyncSession. Все его репозитории используют её. Выход откатывает ещё открытую транзакцию и закрывает сессию. |
| [Репозитории](../../app/repositories/) и [модели](../../app/models/) | SQLAlchemy 2.0 Async, параметры запросов привязаны к SQL. ORM описывает существующие таблицы, а Alembic разворачивает схему. Большинство чтений явно используют `raiseload("*")`, чтобы не загружать связи вместе с базовыми полями. |
| [Схемы](../../app/schemas/), [исключения](../../app/exceptions/), [ядро](../../app/core/) | DTO Pydantic v2, предметные ошибки, конфигурация, Argon2id и JWT. Отдельных используемых перечислений из `app/enums/` нет. Допустимые значения задаются `Literal`, SQL-ограничениями и строками в коде. |
| [Миграции](../../migrations/versions/), [служебные команды](../../app/commands/) | Фактический путь Alembic — `migrations/versions/`. Команды создания первого администратора и синхронизации статусов запускаются отдельно. Директории `scripts/` нет. |
| [Тесты](../../tests/) | pytest, TestClient, pytest-asyncio, реальные проверки PostgreSQL. `conftest.py` подменяет engine с `NullPool` для интеграционного режима. |

UoW публикует `users`, `membership_plans`, `plan_price_history`, `memberships`, `membership_freezes`, `payments`. `commit()` и `rollback()` требуют активной сессии. `detach(entity)` делает `expunge`: читающие сервисы Auth и User используют его перед откатом чтения, чтобы скалярные поля пользователя остались доступны после выхода. Непредвиденное исключение до commit оставляет выходу UoW откат. Если commit уже прошёл, более поздняя ошибка сериализации ответа в роутере его не отменяет.

### JWT и права

`create_access_token(user_id: UUID) -> str` подписывает HS256, кладёт `sub` (UUID), `iat` и `exp` (секунды UTC), `iss`, `aud`, `token_type=access`. `decode_access_token(token: str) -> TokenPayloadSchema` требует эти claims, проверяет подпись, алгоритм, сроки, issuer и audience через PyJWT, затем типы через Pydantic. Роль и активность читаются из `users` на каждый защищённый запрос. После деактивации прежний токен получает `403`. После реактивации ещё действующий токен снова принимается. Refresh, blacklist, смена пароля и серверный logout не реализованы.

OAuth2 Password Flow с относительным `tokenUrl="api/v1/auth/login"`. `get_current_user` проверяет Bearer и активность. `require_roles(*allowed_roles)` делает проверку роли после `get_current_user`. `require_roles()` со списком нулевой длины выбрасывает `ValueError("At least one role is required")` при создании зависимости. Право владельца проверяется отдельным сервисом по `memberships.user_id`, для платежа — через связанный абонемент. Для заморозки и возврата SQL повторно проверяет полномочия под блокировками.

`hash_password(password: str) -> str` использует Argon2id. `verify_password(password: str, password_hash: str) -> bool` возвращает `False` при несовпадении и известных ошибках невалидного хеша. Auth использует запасной хеш для неизвестного email и проверяет активность после проверки пароля. Хеширование и проверка выполняются в рабочих потоках через `asyncio.to_thread`. В моделях ответа пользователя нет hash и пароля. Особенность ответа `422` описана ниже.

## 2. Конфигурация и запуск

| Источник | Значения |
|---|---|
| [Settings](../../app/core/config.py) | `DB_HOST=db`, `DB_PORT=5432`, `DB_NAME=fitness_db`, `DB_USER=fitness_app`. `DB_PASSWORD` обязателен. DSN Python собирается через `URL.create("postgresql+asyncpg", ...)`. Pydantic читает окружение и `.env`, неизвестные поля игнорируются. |
| JWT | `JWT_SECRET_KEY` обязателен, минимум 32 байта UTF-8 и не одни пробелы. `JWT_ALGORITHM=HS256` единственно допустим. `JWT_ACCESS_TOKEN_EXPIRE_MINUTES=30`, целое больше нуля. `JWT_ISSUER=fitness-management-service`, `JWT_AUDIENCE=fitness-management-service-api`, непустые. |
| [Compose приложения](../../compose.yaml), [пример окружения](../../.env.example) | PostgreSQL 17 Alpine, сервисы `db` и `api`, том `postgres_data`. Публикация только на `127.0.0.1`, порт базы `POSTGRES_PORT` (5433), API `API_PORT` (8000). Пароли через `POSTGRES_PASSWORD`, `APP_DB_PASSWORD`, `MIGRATOR_DB_PASSWORD`. Заполнитель JWT из примера нужно заменить. |
| [Alembic](../../migrations/env.py) | Читает отдельный `DATABASE_URL` после `load_dotenv()`. Драйвер `postgresql` заменяется на `postgresql+asyncpg`. URL должен указывать на ту же БД под владельцем таблиц. `.env.example` не содержит `DATABASE_URL`. Compose ожидает готовность сервера через `pg_isready`, миграции автоматически не запускает. |
| [Образ](../../Dockerfile), [зависимости](../../requirements.txt), [dev-зависимости](../../requirements-dev.txt) | Python 3.12 Slim, непривилегированный `appuser`, FastAPI, Uvicorn, SQLAlchemy 2.0 Async, asyncpg, Alembic, Pydantic v2 через зависимости, PyJWT, argon2-cffi, email-validator и python-multipart. Тестовые зависимости — pytest, pytest-asyncio, httpx. Версии заданы диапазонами, точный набор фиксировать в отчёте. |
| [Тестовый Compose](../../compose.test.yaml) и [пример](../../.env.test.example) | БД `fitness_test`, отдельный том, порт 5434. `DATABASE_URL` для мигратора и `TEST_DATABASE_URL` для `fitness_app`. Нужны три пароля с префиксом `TEST_`. |

`docker compose up --build -d` поднимает локальные сервисы. `venv/bin/alembic upgrade head` применяет миграции к явно настроенной БД. `GET /health/db` подтверждает подключение от приложения и имя роли. Это проверка подключения и запроса `current_user`, а не проверка версии схемы.

Команды:
- `venv/bin/python -m app.commands.create_admin --full-name "Audit Admin" --email audit-admin@example.com` запрашивает пароль дважды через TTY. После нормализации и хеширования выполняет `LOCK TABLE public.users IN SHARE ROW EXCLUSIVE MODE`, проверяет отсутствие любого администратора и уникальность email. Создаёт одного admin. Использует `DATABASE_URL`, отклоняет `fitness_app`. Повтор при существующем admin завершается с кодом 1 и `An administrator already exists.`. Зарегистрированный email при отсутствии admin — код 1 и `Email is already registered.`.
- `venv/bin/python -m app.commands.sync_membership_statuses --batch-size 100` принимает 1..1000, использует URL владельца, отдельный engine и вызывает `MembershipService.synchronize_statuses`. Вывод `Memberships updated: <N>`. Планировщика и публичного endpoint для этой команды нет.

## 3. ORM и границы использования

| Модель / таблица | Назначение сейчас |
|---|---|
| `User / users` | UUID, email, password_hash, роль, активность. Регистрация, логин, пользователи и акторы операций. |
| `MembershipPlan / membership_plans` | BigInteger Identity, имя, условия, цена `Numeric(12,2)`, статус активности. Каталог тарифов. |
| `PlanPriceHistory / plan_price_history` | BigInteger Identity, FK к тарифу, две цены, nullable автор, время. API чтения реализован, запись ждёт C. |
| `Membership / memberships` | UUID, владелец, тариф, снимки `purchased_*`, сроки, visits_left и статус. Чтение и жизненный цикл. Создание через SQL-функцию покупки ждёт C. |
| `MembershipFreeze / membership_freezes` | UUID, абонемент, диапазон и число дней. История и заморозка доступны. |
| `Payment / payments` | UUID, абонемент, операция, сумма, метод, статус, время. Чтение истории и возврат. |
| `Trainer / trainers`, `TrainerSpecialization / trainer_specializations`, `Room / rooms`, `ClassType / class_types` | ORM и DDL B. Создание аккаунта тренера записывает только `users`. HTTP-операций для этих четырёх таблиц нет. |
| `ClassSession / class_sessions`, `ClassBooking / class_bookings`, `MembershipUsage / membership_usage` | ORM и DDL B. Жизненный цикл A читает начало занятия, состояние booked и факт дебета. Создание брони, check-in, no-show и компенсация в B отсутствуют. |
| `Visit / visits` | ORM и DDL, без API/операций посещения в текущем срезе. |
| `AuditLog / audit_logs` | ORM и DDL, без приложения или триггера, записывающего события. |

PostgreSQL-ограничения и индексы задокументированы в разделе 11. Модели зарегистрированы через [app/models/__init__.py](../../app/models/__init__.py), свойство Alembic `target_metadata = Base.metadata`. ORM и миграции — источники текущей схемы, SQL в `docs/database/` служит эталоном сравнения.

## 4. Репозитории

У каждого ниже `__init__(self, session: AsyncSession) -> None`. Идентификаторы `*_id` ссылаются на соответствующие PK, `user_id` — владелец, `client_id` и `admin_id` — акторы. Репозитории не выполняют commit и rollback. Если ветка явно не выполняет flush, записывающие SQL-функции уже выполняют SQL внутри транзакции. Для чтений отсутствие строки означает `None` для optional, `[]` для списка, `0` для count/sum и `False` для EXISTS. Ошибки SQLAlchemy/asyncpg передаются вызывающему коду, а конкретные SQLSTATE перечислены в разделе 8. Репозитории с `FOR UPDATE` требуют соответствующих прав на таблицу.

Общие параметры: `limit` — размер, `offset` — смещение, `sort_by` — поле, `sort_order` — направление, `search` — подстрока. `as_of` задаёт момент вычисления статуса. `starts_from/to`, `expires_from/to` и `created_from/to` — включительные нижняя/верхняя границы. `role`, `is_active`, `status`, `operation`, `min_price/max_price` ограничивают выборку соответствующим значением или диапазоном. Значение `None` отключает фильтр.


### UserRepository

[app/repositories/user.py](../../app/repositories/user.py). User, таблица users. Чтение и запись учётных записей.

```python
async def get_all(self, *, role: UserRole | None=None, is_active: bool | None=None, search: str | None=None, limit: int=20, offset: int=0, sort_by: UserSortField='created_at', sort_order: UserSortOrder='desc') -> list[User]
```

SELECT списка пользователей по роли, активности и имени/email. Поиск trim + без учёта регистра, спецсимволы LIKE экранируются. Сортировка по whitelist с ID ASC для равных ключей, кроме сортировки по ID. Неизвестный ключ при прямом вызове — KeyError.

```python
async def count(self, *, role: UserRole | None=None, is_active: bool | None=None, search: str | None=None) -> int
```

SELECT count по тем же условиям без сортировки и страницы.

```python
async def get_by_id(self, user_id: UUID) -> User | None
```

SELECT пользователя по UUID.

```python
async def get_by_id_for_update(self, user_id: UUID) -> User | None
```

SELECT FOR UPDATE по UUID с populate_existing.

```python
async def update(self, user: User, *, full_name: str | None=None, is_active: bool | None=None) -> User
```

Применяет full_name и is_active к переданному объекту user. None означает не менять поле. Flush UPDATE при изменении, возвращает user. CHECK и права проверяет БД.

```python
async def get_by_email(self, email: str) -> User | None
```

SELECT по email.strip().lower().

```python
async def create(self, *, full_name: str, email: str, password_hash: str, role: str) -> User
```

INSERT users. full_name, email, password_hash и role — готовые значения от сервиса. Flush и возврат созданного User с server defaults. Конфликт email — 23505 users_email_key.

### MembershipPlanRepository

[app/repositories/membership_plan_repository.py](../../app/repositories/membership_plan_repository.py). MembershipPlan, таблица membership_plans. Каталог и шлюз к смене цены C.

```python
async def get_by_id(self, plan_id: int) -> MembershipPlan | None
```

SELECT по числовому PK.

```python
async def get_by_id_for_update(self, plan_id: int) -> MembershipPlan | None
```

SELECT FOR UPDATE по PK с populate_existing.

```python
async def get_by_name(self, name: str) -> MembershipPlan | None
```

SELECT точного имени, без преобразования. Сервис подаёт нормализованное имя.

```python
async def get_all(self, *, is_active: bool | None=None, min_price: Decimal | None=None, max_price: Decimal | None=None, search: str | None=None, limit: int=20, offset: int=0, sort_by: PlanSortField='id', sort_order: PlanSortOrder='asc') -> list[MembershipPlan]
```

SELECT по активности, включительным ценовым границам и имени. Поиск по имени trim + без учёта регистра с autoescape. Сортировка по whitelist, ID ASC для совпавших значений. Неизвестный ключ при прямом вызове — KeyError.

```python
async def count(self, *, is_active: bool | None=None, min_price: Decimal | None=None, max_price: Decimal | None=None, search: str | None=None) -> int
```

SELECT count с теми же четырьмя фильтрами.

```python
async def create(self, *, name: str, description: str | None, duration_days: int, visit_limit: int, freeze_days_limit: int, price: Decimal) -> MembershipPlan
```

INSERT из имени, nullable описания, срока, лимитов и Decimal цены. Flush, поля ID и is_active из БД. Конфликт имени — 23505 membership_plans_name_key.

```python
async def update(self, plan: MembershipPlan, changes: Mapping[str, object]) -> None
```

Из changes применяет только name, description, duration_days, visit_limit, freeze_days_limit к plan. Flush UPDATE. Иной ключ — ValueError «Only editable plan attributes may be updated». Null допустим для description в HTTP-схеме.

```python
async def update_status(self, plan: MembershipPlan, is_active: bool) -> None
```

Присваивает plan.is_active и делает flush. При том же значении UPDATE может отсутствовать.

```python
async def change_price(self, plan: MembershipPlan, price: Decimal, admin_id: UUID) -> None
```

SELECT проверяет наличие и EXECUTE для public.change_membership_plan_price(bigint,numeric,uuid). Вызов функции с plan.id, Decimal price и admin_id, refresh поля price. Сам строку не блокирует, блокировку получает сервис. Нет функции/права — PlanPriceHistoryUnavailableError.

### PlanPriceHistoryRepository

[app/repositories/plan_price_history_repository.py](../../app/repositories/plan_price_history_repository.py). PlanPriceHistory, таблица plan_price_history. Только чтение.

```python
async def get_by_plan_id(self, plan_id: int, limit: int=20, offset: int=0) -> list[PlanPriceHistory]
```

SELECT истории тарифа. Сортировка changed_at DESC, затем id DESC. limit и offset задают страницу.

```python
async def count_by_plan_id(self, plan_id: int) -> int
```

SELECT count записей истории по plan_id.

### MembershipRepository

[app/repositories/membership_repository.py](../../app/repositories/membership_repository.py). Membership, таблица memberships. Для статуса читает MembershipFreeze через SQL-функцию. Проверки бронирований и дебетов обращаются к ClassBooking, ClassSession и MembershipUsage через SQL. MembershipWithStatus = tuple[Membership, MembershipStatus].

```python
async def get_by_id(self, membership_id: UUID) -> Membership | None
```

SELECT ORM-строки с сохранённым статусом.

```python
async def get_by_id_for_update(self, membership_id: UUID) -> Membership | None
```

SELECT FOR UPDATE по UUID с populate_existing. Используется после блокировки владельца.

```python
async def get_by_id_with_status(self, membership_id: UUID, *, as_of: datetime) -> MembershipWithStatus | None
```

SELECT ORM-строки вместе с membership_effective_status для as_of.

```python
async def get_effective_status(self, membership_id: UUID, *, as_of: datetime) -> MembershipStatus | None
```

SELECT результата той же SQL-функции без выдачи ORM-строки.

```python
async def get_live_by_user_id(self, user_id: UUID, *, as_of: datetime) -> MembershipWithStatus | None
```

SELECT кандидата со сохранённым active/frozen, starts_at ≤ as_of и вычисленным active/frozen. Возвращает пару либо None. Без блокировок и записей.

```python
async def get_live_by_user_id_for_update(self, user_id: UUID) -> Membership | None
```

SELECT FOR UPDATE сохранённого active/frozen владельца, даже если фактически просрочен. populate_existing. Для акторов с правами блокировки после users.

```python
async def get_by_user_id(self, user_id: UUID, limit: int, offset: int, *, as_of: datetime, status: MembershipStatus | None=None) -> list[MembershipWithStatus]
```

Делегирует get_all с user_id, as_of, status, limit, offset.

```python
async def count_by_user_id(self, user_id: UUID, *, as_of: datetime, status: MembershipStatus | None=None) -> int
```

Делегирует count по владельцу и вычисленному статусу.

```python
async def get_all(self, *, as_of: datetime, user_id: UUID | None=None, plan_id: int | None=None, status: MembershipStatus | None=None, starts_from: datetime | None=None, starts_to: datetime | None=None, expires_from: datetime | None=None, expires_to: datetime | None=None, limit: int=20, offset: int=0) -> list[MembershipWithStatus]
```

SELECT пар с фильтрами владельца, тарифа, вычисленного статуса и времени. Сортировка created_at DESC, id DESC.

```python
async def count(self, *, as_of: datetime, user_id: UUID | None=None, plan_id: int | None=None, status: MembershipStatus | None=None, starts_from: datetime | None=None, starts_to: datetime | None=None, expires_from: datetime | None=None, expires_to: datetime | None=None) -> int
```

SELECT count с теми же условиями, без страницы.

```python
async def create(self, membership: Membership) -> Membership
```

Принимает ORM Membership с заполненными атрибутами. add + flush INSERT, возвращает ORM. Для сессии с правом INSERT, HTTP-покупка сюда не обращается.

```python
async def update_status(self, membership: Membership, status: MembershipStatus) -> Membership
```

Устанавливает сохранённый status, flush UPDATE, возвращает тот же ORM. Вызывающая сторона обеспечивает блокировки и транзакцию.

```python
async def synchronize_status(self, membership: Membership, *, as_of: datetime) -> Membership
```

Flush существующих изменений сессии, SELECT вычисленного статуса. Для отличающегося результата вызывает update_status. Вызывающий код держит блокировки владельца и абонемента.

```python
async def get_status_sync_candidates(self, *, as_of: datetime, limit: int, after: tuple[UUID, UUID] | None=None) -> list[tuple[UUID, UUID]]
```

SELECT пар (user_id,id) со сохранённым active/frozen и отличным вычисленным статусом. limit и курсор after=(user_id,id), порядок обоих UUID ASC. Без блокировки.

```python
async def count_booked(self, membership_id: UUID) -> int
```

SELECT public.count_membership_bookings, только записи со статусом booked.

```python
async def has_booked_in_period(self, membership_id: UUID, starts_at: datetime, ends_at: datetime) -> bool
```

SELECT public.membership_has_bookings_during, занятие с началом в [starts_at,ends_at) и статусом брони booked.

```python
async def has_visit_debit(self, membership_id: UUID) -> bool
```

SELECT public.membership_has_visit_debit, существование delta=-1, включая компенсированный дебет.

```python
async def purchase(self, user_id: UUID, plan_id: int, payment_method: PaymentMethod) -> tuple[UUID, UUID]
```

Проверяет наличие и EXECUTE для public.purchase_membership(uuid,bigint,text). Передаёт владельца, ID тарифа и cash/card. Ожидает ровно одну строку (membership_id,payment_id). Без функции или права — MembershipPurchaseUnavailableError. Неверное число строк — NoResultFound / MultipleResultsFound. Блокировки и INSERT делегируются отсутствующей функции C.

### MembershipFreezeRepository

[app/repositories/membership_freeze_repository.py](../../app/repositories/membership_freeze_repository.py). MembershipFreeze, таблица membership_freezes. История и транзакционный вызов заморозки.

```python
async def get_by_id(self, freeze_id: UUID) -> MembershipFreeze | None
```

SELECT заморозки по freeze_id.

```python
async def get_by_membership_id(self, membership_id: UUID, limit: int=20, offset: int=0) -> list[MembershipFreeze]
```

SELECT истории membership_id, starts_at DESC и id DESC, limit/offset.

```python
async def count_by_membership_id(self, membership_id: UUID) -> int
```

SELECT count заморозок абонемента.

```python
async def get_current_freeze(self, membership_id: UUID, at: datetime) -> MembershipFreeze | None
```

SELECT записи, содержащей момент at в полуоткрытом интервале [starts_at,ends_at).

```python
async def get_total_frozen_days(self, membership_id: UUID) -> int
```

SELECT coalesce(sum(days_count),0) без ограничения по дате.

```python
async def create(self, freeze: MembershipFreeze) -> MembershipFreeze
```

add + flush INSERT готовой ORM-заморозки. Прямой вызов требует привилегированной сессии, не используется HTTP-заморозкой.

```python
async def freeze_membership(self, client_id: UUID, membership_id: UUID, days_count: int) -> UUID
```

SELECT public.freeze_membership(client_id,membership_id,days_count) возвращает UUID. SQL блокирует пользователя и абонемент, INSERT заморозки и UPDATE срока/статуса. Возможны FM111–FM115, FM118 и ошибки ограничений.

### PaymentRepository

[app/repositories/payment_repository.py](../../app/repositories/payment_repository.py). Payment и Membership, таблицы payments и memberships. Чтение платежей и транзакционный возврат.

```python
async def get_by_id(self, payment_id: UUID) -> Payment | None
```

SELECT конкретного платежа.

```python
async def get_by_membership_id(self, membership_id: UUID) -> list[Payment]
```

SELECT всех операций по абонементу, created_at DESC и id DESC, без страницы.

```python
async def get_successful_purchase(self, membership_id: UUID) -> Payment | None
```

SELECT purchase со статусом succeeded по membership_id.

```python
async def get_successful_refund(self, membership_id: UUID) -> Payment | None
```

SELECT refund со статусом succeeded по membership_id.

```python
async def refund_membership(self, admin_id: UUID, membership_id: UUID) -> UUID
```

SELECT public.refund_membership(admin_id,membership_id) возвращает UUID платежа. SQL блокирует пользователей и абонемент, INSERT refund и UPDATE cancelled. Возможны FM111, FM112, FM116, FM117 и ошибки ограничений.

```python
async def get_by_user_id(self, user_id: UUID, limit: int, offset: int, *, operation: PaymentOperation | None=None, status: PaymentStatus | None=None, created_from: datetime | None=None, created_to: datetime | None=None) -> list[Payment]
```

SELECT JOIN с memberships, фильтр владельца, типа операции, статуса и времени. Сортировка created_at DESC и id DESC, limit/offset.

```python
async def count_by_user_id(self, user_id: UUID, *, operation: PaymentOperation | None=None, status: PaymentStatus | None=None, created_from: datetime | None=None, created_to: datetime | None=None) -> int
```

SELECT count с теми же JOIN и фильтрами без страницы.


## 5. Сервисы

У всех сервисов конструктор `__init__(self, uow_factory: Callable[[], UnitOfWork]) -> None`. Аргументы типов Schema валидируются при построении DTO. Сервис при прямом вызове принимает аргументы из доверенного приложения, а HTTP-роль проверяется роутером, если ниже не указана дополнительная проверка в БД. Пагинация и UUID описаны в разделах 4 и 7.

### UserService

[app/services/user.py](../../app/services/user.py). Учётные записи, доступ через uow.users. Auth и HTTP используют get_user для чтения роли и активности.

```python
async def register_client(self, data: UserCreateSchema) -> User
```

UserCreateSchema подаётся после валидации. Нормализует email, проверяет дубликат, хеширует пароль в потоке, создаёт users с role=client. Flush в репозитории и commit в сервисе. Возвращает ORM User. При предварительном конфликте и 23505 users_email_key → UserAlreadyExistsError, транзакция откатывается. Блокировка строки не нужна, гонку закрывает UNIQUE.

```python
async def create_trainer_account(self, data: TrainerAccountCreateSchema) -> User
```

TrainerAccountCreateSchema с теми же ограничениями. Та же транзакция и ошибки, роль trainer. Создаёт строку users. Профиль trainers и специализации остаются за B. Admin проверяется роутером.

```python
async def get_user(self, user_id: UUID) -> User
```

user_id — UUID искомого пользователя. SELECT, при отсутствии UserNotFoundError. expunge перед выходом UoW. Без записи и блокировки, чтение сворачивается выходом UoW.

```python
async def get_users(self, *, role: UserRole | None=None, is_active: bool | None=None, search: str | None=None, limit: int=20, offset: int=0, sort_by: UserSortField='created_at', sort_order: UserSortOrder='desc') -> UserListSchema
```

Admin проверяется роутером. Применяет фильтры роли, активности и поиска, сортировку и страницу. Отдельный count с теми же условиями. Возвращает UserListSchema. Без блокировки и изменений.

```python
async def update_current_user(self, user_id: UUID, data: UserUpdateSchema) -> User
```

user_id из JWT, data с новым именем или пустым PATCH. Берёт users FOR UPDATE. Проверяет существование и активность, меняет только full_name, делает commit, возвращает User. UserNotFoundError / InactiveUserError откатывают операцию.

```python
async def update_user_status(self, admin_id: UUID, user_id: UUID, is_active: bool) -> User
```
admin_id из JWT, user_id — цель, is_active — новое значение. Цель блокируется. Отсутствие → UserNotFoundError, отключение себя → SelfDeactivationError. Flush и commit только изменения is_active. Текущая роль администратора проверяется HTTP-зависимостью до этой транзакции.

### AuthService

[app/services/auth_service.py](../../app/services/auth_service.py). Пароль и выдача токена. Использует uow.users, LoginSchema, TokenSchema и Argon2id.

```python
async def authenticate_user(self, data: LoginSchema) -> User
```

Читает нормализованный data.email, проверяет data.password с хешем пользователя или запасным хешем в рабочем потоке. Ошибка пары → InvalidCredentialsError. Верный пароль неактивного аккаунта → InactiveUserError. Успех возвращает отсоединённый User. UoW только читает и завершается без commit. SELECT без блокировки.

```python
async def login(self, data: LoginSchema) -> TokenSchema
```

Вызывает authenticate_user, затем создаёт JWT и TokenSchema. Ошибки те же. Второй UoW и записи в БД отсутствуют.

### MembershipPlanService

[app/services/membership_plan_service.py](../../app/services/membership_plan_service.py). Работает с uow.membership_plans и uow.plan_price_history. HTTP передаёт флаг просмотра неактивных либо UUID администратора.

```python
async def create_plan(self, data: MembershipPlanCreateSchema) -> MembershipPlanReadSchema
```

Из валидированной MembershipPlanCreateSchema берёт название, описание, цену, срок и лимиты. SELECT точного имени, INSERT активного тарифа, проверка DTO и commit. Дубликат до вставки или 23505 membership_plans_name_key → MembershipPlanAlreadyExistsError. Блокировки строки нет.

```python
async def get_plan(self, plan_id: int, *, include_inactive: bool=False) -> MembershipPlanReadSchema
```

plan_id и разрешение include_inactive. SELECT. Отсутствие → MembershipPlanNotFoundError, скрытый неактивный → MembershipPlanInactiveError. Возвращает MembershipPlanReadSchema. Без commit и блокировки.

```python
async def get_plans(self, *, include_inactive: bool=False, is_active: bool | None=None, min_price: Decimal | None=None, max_price: Decimal | None=None, search: str | None=None, limit: int=20, offset: int=0, sort_by: PlanSortField='id', sort_order: PlanSortOrder='asc') -> MembershipPlanListSchema
```

Использует активность, диапазон цен, поиск, сортировку, размер и смещение. Для обычного пользователя принудительно is_active=True. Запрос is_active=False у него возвращает пустую страницу сразу. Раздельные чтения page/count без блокировки и записи.

```python
async def update_plan(self, plan_id: int, data: MembershipPlanUpdateSchema, *, admin_id: UUID) -> MembershipPlanReadSchema
```

plan_id, PATCH-модель, admin_id из JWT. SELECT FOR UPDATE, проверка существования. Для нового имени — проверка уникальности. Обычные поля обновляются отдельно от price. Реально изменившаяся цена требует вызова функции C и refresh. Пустая правка и та же цена обходятся без вызова C. Валидирует результат и commit. Отсутствие, дубликат и недоступность истории преобразуются в предметные ошибки. При отказе C откатывается весь PATCH, включая другие поля.

```python
async def update_plan_status(self, plan_id: int, is_active: bool) -> MembershipPlanReadSchema
```

Блокирует тариф, при отсутствии MembershipPlanNotFoundError. Устанавливает is_active, валидирует DTO, commit. Не меняет купленные снимки и не удаляет строки.

```python
async def get_price_history(self, plan_id: int, *, limit: int=20, offset: int=0) -> PlanPriceHistoryListSchema
```

Проверяет существование тарифа даже для пустой истории. Затем SELECT страницы и count по plan_id, включая неактивный тариф. Возврат PlanPriceHistoryListSchema или MembershipPlanNotFoundError. Без записи.

### MembershipService

[app/services/membership_service.py](../../app/services/membership_service.py). Использует uow.memberships, uow.membership_freezes, uow.payments и uow.users. Схемы входа и результата указаны в сигнатурах.

```python
async def freeze_membership(self, client_id: UUID, membership_id: UUID, data: MembershipFreezeCreateSchema) -> MembershipFreezeResultSchema
```

client_id из JWT, UUID абонемента, days_count. Делегирует SQL проверку владельца, активности аккаунта, статуса, лимита и броней. Users FOR UPDATE → membership FOR UPDATE. SQL вставляет membership_freezes и продлевает memberships. Python читает обе записи, проверяет принадлежность, статус и дни, валидирует DTO и commit. Расхождение в результате → RuntimeError и rollback. Предметные конфликты и временные SQL-ошибки — раздел 8.

```python
async def get_membership_freezes(self, membership_id: UUID, *, user_id: UUID, is_admin: bool=False, limit: int=20, offset: int=0) -> MembershipFreezeListSchema
```

Проверяет наличие и владельца или is_admin, затем читает страницу и count истории. MembershipNotFoundError / MembershipAccessDeniedError либо MembershipFreezeListSchema. Без блокировки и изменения.

```python
async def refund_membership(self, admin_id: UUID, membership_id: UUID) -> MembershipRefundResultSchema
```

admin_id из JWT и UUID абонемента. SQL блокирует двух пользователей в порядке UUID (или одного при совпадении), затем абонемент. Проверяет роль, отсутствие возврата, отмены, booked и любого дебета, наличие успешной оплаты соответствующей суммы. INSERT refund с методом исходной оплаты, UPDATE статуса cancelled. Python перечитывает purchase/refund и абонемент, валидирует связи, поля результата и commit. Ошибка или неожиданная запись откатывает обе операции.

```python
async def synchronize_statuses(self, *, batch_size: int=100) -> int
```

batch_size 1..1000, иначе ValueError. Ищет устаревшие сохранённые active/frozen по курсору (user_id,id) с фиксированным временем отбора. Для каждой строки отдельный UoW, блокирует пользователя, затем абонемент и перепроверяет владельца/сохранённый статус и время. Изменённый статус коммитится, число изменений возвращается. Команда не является общей транзакцией на всю выборку: при ошибке уже завершённые строки остаются обработанными. Требуются привилегии владельца. Cancelled и иные terminal-записи не являются кандидатами.

```python
async def purchase_membership(self, user_id: UUID, data: MembershipPurchaseSchema) -> MembershipPurchaseResultSchema
```

user_id клиента из JWT, в data только plan_id и payment_method. В одном UoW вызывает шлюз C, затем читает обе записи и проверяет владельца, тариф, связь платежа, вид purchase, succeeded, способ и сумму снимка. Неверный результат → RuntimeError до commit. При успехе валидирует DTO и commit. До поставки C результат — MembershipPurchaseUnavailableError, записей нет. Планируемые INSERT memberships/payments, актуализация старого статуса и блокировки пользователя, старого абонемента и тарифа принадлежат функции C. Преобразуются FM101–FM104 и точный UNIQUE одного живого абонемента.

```python
async def get_active_membership(self, user_id: UUID) -> MembershipReadSchema
```

По владельцу и текущему datetime UTC читает парный результат get_live_by_user_id. Отсутствие → MembershipNotFoundError. Замороженный считается действующим. Возвращает вычисленный статус без записи и блокировки.

```python
async def get_user_memberships(self, user_id: UUID, *, status: MembershipStatus | None=None, limit: int=20, offset: int=0) -> MembershipListSchema
```

История владельца по вычисленному статусу и пагинации. Один as_of для items и total. Возвращает MembershipListSchema, пустая история нормальна. Без записи.

```python
async def get_membership(self, membership_id: UUID, *, user_id: UUID, is_admin: bool=False) -> MembershipReadSchema
```

Читает запись и вычисленный статус. Отсутствие → MembershipNotFoundError, UUID владельца отличается от user_id и is_admin=False → MembershipAccessDeniedError. Без записи.

```python
async def get_memberships(self, *, user_id: UUID | None=None, plan_id: int | None=None, status: MembershipStatus | None=None, starts_from: datetime | None=None, starts_to: datetime | None=None, expires_from: datetime | None=None, expires_to: datetime | None=None, limit: int=20, offset: int=0) -> MembershipListSchema
```

Административная страница. Фильтры user_id, plan_id, вычисленный status, границы начала и окончания плюс limit/offset. Проверка роли и порядка границ в роутере. Один момент для SELECT страницы и count. Без записи.

### PaymentService

[app/services/payment_service.py](../../app/services/payment_service.py). Читает платежи через uow.payments, для владельца использует uow.memberships.

```python
async def get_user_payments(self, user_id: UUID, *, operation: PaymentOperation | None=None, status: PaymentStatus | None=None, created_from: datetime | None=None, created_to: datetime | None=None, limit: int=20, offset: int=0) -> PaymentListSchema
```

user_id из JWT, фильтры operation, status, created_from/to и страница. SELECT JOIN с абонементом по владельцу и отдельный count. Возвращает PaymentListSchema. Без записи и блокировки.

```python
async def get_payment(self, payment_id: UUID, *, user_id: UUID, is_admin: bool=False) -> PaymentReadSchema
```

payment_id — искомый UUID, user_id — актор, is_admin — результат проверки роли. SELECT платежа, при отсутствии PaymentNotFoundError. Для обычного пользователя SELECT абонемента, несовпадение владельца или отсутствующая связь → PaymentAccessDeniedError. Возвращает PaymentReadSchema. Без записи.


## 6. Pydantic-схемы

Имена всех 28 моделей проекта оканчиваются на Schema. Сгенерированные FastAPI `Body_login_…`, `ValidationError` и `HTTPValidationError` — служебные модели фреймворка. Для ответов ORM используются `from_attributes=True` и явный набор полей. DTO без настройки extra используют стандартное игнорирование дополнительных полей, а схемы запроса ниже явно помечены `extra=forbid`. Денежные значения в JSON-ответе — строки. UUID и datetime сериализуются строками. Обязательность означает наличие ключа, даже если его значение может быть null.


### app/schemas/auth.py

[Исходник](../../app/schemas/auth.py).

#### LoginSchema

Внутренняя DTO POST /api/v1/auth/login. Поле формы username переносится в email. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `email` | `EmailStr` | да | — | нет | max length 255, strip до проверки EmailStr, lower после |
| `password` | `str` | да | — | нет | min length 1, repr=False, строка не обрезается |

#### TokenPayloadSchema

Внутренний результат decode_access_token для всех защищённых маршрутов. iss/aud и время сверяет PyJWT. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `sub` | `UUID` | да | — | нет | — |
| `iat` | `int` | да | — | нет | strict |
| `exp` | `int` | да | — | нет | strict |
| `iss` | `str` | да | — | нет | — |
| `aud` | `str` | да | — | нет | — |
| `token_type` | `str` | да | — | нет | только `access` |

#### TokenSchema

Ответ POST /api/v1/auth/login. access_token — подписанный JWT.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `access_token` | `str` | да | — | нет | — |
| `token_type` | `str` | да | — | нет | только `bearer` |

### app/schemas/user.py

[Исходник](../../app/schemas/user.py).

#### TrainerAccountCreateSchema

Вход POST /api/v1/users/trainers. Наследует UserCreateSchema, роль trainer выставляет сервис. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `full_name` | `str` | да | — | нет | min length 1, max length 200, строка после strip непустая, NUL запрещён |
| `email` | `EmailStr` | да | — | нет | max length 255, strip до проверки EmailStr, lower после |
| `password` | `str` | да | — | нет | min length 8, max length 128, repr=False; строка не обрезается |

#### UserCreateSchema

Вход POST /api/v1/auth/register. Роль client выставляет сервис. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `full_name` | `str` | да | — | нет | min length 1, max length 200, строка после strip непустая, NUL запрещён |
| `email` | `EmailStr` | да | — | нет | max length 255, strip до проверки EmailStr, lower после |
| `password` | `str` | да | — | нет | min length 8, max length 128, repr=False; строка не обрезается |

#### UserListSchema

Ответ GET /api/v1/users.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `items` | `list[UserReadSchema]` | да | — | нет | — |
| `total` | `int` | да | — | нет | — |
| `limit` | `int` | да | — | нет | — |
| `offset` | `int` | да | — | нет | — |

#### UserReadSchema

Выход регистрации, создания тренера, GET/PATCH /api/v1/users/me, GET /api/v1/users/{user_id}, PATCH /api/v1/users/{user_id}/status и элемент UserListSchema. Поле role типизировано str, домен ограничивает БД.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `id` | `UUID` | да | — | нет | — |
| `full_name` | `str` | да | — | нет | — |
| `email` | `EmailStr` | да | — | нет | — |
| `role` | `str` | да | — | нет | — |
| `is_active` | `bool` | да | — | нет | — |
| `created_at` | `datetime` | да | — | нет | — |

#### UserStatusUpdateSchema

Вход PATCH /api/v1/users/{user_id}/status. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `is_active` | `bool` | да | — | нет | strict |

#### UserUpdateSchema

Вход PATCH /api/v1/users/me. Пустой объект — не менять имя. Явный null запрещён. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `full_name` | `str` | нет | внутренний None | нет | min length 1, max length 200, строка после strip непустая, NUL запрещён, внутренний default только при отсутствии поля, явный null отклоняется |

### app/schemas/membership_plan.py

[Исходник](../../app/schemas/membership_plan.py).

#### MembershipPlanCreateSchema

Вход POST /api/v1/membership-plans. Активность задаётся server default. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `name` | `str` | да | — | нет | min length 1, max length 120, strip до проверки длины, NUL запрещён |
| `description` | `str / None` | нет | `null` | да | NUL запрещён, пробелы сохраняются |
| `duration_days` | `int` | да | — | нет | ≤ 2147483647, > 0, strict |
| `visit_limit` | `int` | да | — | нет | ≤ 2147483647, > 0, strict |
| `freeze_days_limit` | `int` | нет | `0` | нет | ≥ 0, ≤ 2147483647, strict |
| `price` | `Decimal` | да | — | нет | > 0, максимум 12 цифр и 2 дробных, quantize(0.01), JSON число или строка |

#### MembershipPlanListSchema

Ответ GET /api/v1/membership-plans.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `items` | `list[MembershipPlanReadSchema]` | да | — | нет | — |
| `total` | `int` | да | — | нет | — |
| `limit` | `int` | да | — | нет | — |
| `offset` | `int` | да | — | нет | — |

#### MembershipPlanReadSchema

Ответ POST каталога, GET/PATCH тарифа по ID и PATCH статуса, элемент MembershipPlanListSchema.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `id` | `int` | да | — | нет | — |
| `name` | `str` | да | — | нет | — |
| `description` | `str / None` | да | — | да | — |
| `duration_days` | `int` | да | — | нет | — |
| `visit_limit` | `int` | да | — | нет | — |
| `freeze_days_limit` | `int` | да | — | нет | — |
| `price` | `Decimal` | да | — | нет | сериализация в JSON строкой |
| `is_active` | `bool` | да | — | нет | — |

#### MembershipPlanStatusSchema

Вход PATCH /api/v1/membership-plans/{plan_id}/status. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `is_active` | `bool` | да | — | нет | strict |

#### MembershipPlanUpdateSchema

Вход PATCH /api/v1/membership-plans/{plan_id}. exclude_unset=True отличает отсутствующее description от null, null очищает описание. Другие null запрещены. Пустой объект допустим. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `name` | `str` | нет | внутренний None | нет | min length 1, max length 120, strip до проверки длины, NUL запрещён, внутренний default только при отсутствии поля, явный null отклоняется |
| `description` | `str / None` | нет | `null` | да | NUL запрещён, пробелы сохраняются |
| `duration_days` | `int` | нет | внутренний None | нет | ≤ 2147483647, > 0, strict, внутренний default только при отсутствии поля, явный null отклоняется |
| `visit_limit` | `int` | нет | внутренний None | нет | ≤ 2147483647, > 0, strict, внутренний default только при отсутствии поля, явный null отклоняется |
| `freeze_days_limit` | `int` | нет | внутренний None | нет | ≥ 0, ≤ 2147483647, strict, внутренний default только при отсутствии поля, явный null отклоняется |
| `price` | `Decimal` | нет | внутренний None | нет | > 0, максимум 12 цифр и 2 дробных, quantize(0.01), JSON число или строка, внутренний default только при отсутствии поля, явный null отклоняется |

#### PlanPriceHistoryListSchema

Ответ GET /api/v1/membership-plans/{plan_id}/price-history.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `items` | `list[PlanPriceHistoryReadSchema]` | да | — | нет | — |
| `total` | `int` | да | — | нет | — |
| `limit` | `int` | да | — | нет | — |
| `offset` | `int` | да | — | нет | — |

#### PlanPriceHistoryReadSchema

Строка для GET /api/v1/membership-plans/{plan_id}/price-history.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `id` | `int` | да | — | нет | — |
| `plan_id` | `int` | да | — | нет | — |
| `old_price` | `Decimal` | да | — | нет | сериализация в JSON строкой |
| `new_price` | `Decimal` | да | — | нет | сериализация в JSON строкой |
| `changed_by` | `UUID / None` | да | — | да | — |
| `changed_at` | `datetime` | да | — | нет | — |

### app/schemas/membership.py

[Исходник](../../app/schemas/membership.py).

#### MembershipListSchema

Ответ GET /api/v1/memberships/me и GET /api/v1/memberships.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `items` | `list[MembershipReadSchema]` | да | — | нет | — |
| `total` | `int` | да | — | нет | — |
| `limit` | `int` | да | — | нет | — |
| `offset` | `int` | да | — | нет | — |

#### MembershipPurchaseResultSchema

Успешный ответ POST /api/v1/memberships/purchase после интеграции C.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `membership` | `MembershipReadSchema` | да | — | нет | — |
| `payment` | `PaymentReadSchema` | да | — | нет | — |

#### MembershipPurchaseSchema

Вход POST /api/v1/memberships/purchase. Покупатель берётся из JWT, цена, срок, остаток и статус из SQL-операции. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `plan_id` | `int` | да | — | нет | ≤ 9223372036854775807, > 0, strict |
| `payment_method` | `str` | да | — | нет | `cash`, `card` |

#### MembershipReadSchema

Ответ GET /api/v1/memberships/me/active и GET /api/v1/memberships/{membership_id}, элемент MembershipListSchema и вложенная модель покупки, заморозки и возврата.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `id` | `UUID` | да | — | нет | — |
| `user_id` | `UUID` | да | — | нет | — |
| `plan_id` | `int` | да | — | нет | — |
| `purchased_price` | `Decimal` | да | — | нет | сериализация в JSON строкой |
| `purchased_duration_days` | `int` | да | — | нет | — |
| `purchased_visit_limit` | `int` | да | — | нет | — |
| `purchased_freeze_days_limit` | `int` | да | — | нет | — |
| `visits_left` | `int` | да | — | нет | — |
| `starts_at` | `datetime` | да | — | нет | — |
| `expires_at` | `datetime` | да | — | нет | — |
| `status` | `str` | да | — | нет | `active`, `frozen`, `exhausted`, `expired`, `cancelled` |
| `created_at` | `datetime` | да | — | нет | — |

#### MembershipRefundResultSchema

Ответ POST /api/v1/memberships/{membership_id}/refund.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `membership` | `MembershipReadSchema` | да | — | нет | — |
| `payment` | `PaymentReadSchema` | да | — | нет | — |

#### MembershipRefundSchema

Вход POST /api/v1/memberships/{membership_id}/refund. Полей нет. Роутер принимает пустое тело, {}, а также JSON null через внешнюю optional-аннотацию. `extra=forbid`.

### app/schemas/membership_freeze.py

[Исходник](../../app/schemas/membership_freeze.py).

#### MembershipFreezeCreateSchema

Вход POST /api/v1/memberships/{membership_id}/freeze. Даты устанавливает сервер. `extra=forbid`.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `days_count` | `int` | да | — | нет | ≥ 1, ≤ 2147483647, strict |

#### MembershipFreezeListSchema

Ответ GET /api/v1/memberships/{membership_id}/freezes.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `items` | `list[MembershipFreezeReadSchema]` | да | — | нет | — |
| `total` | `int` | да | — | нет | — |
| `limit` | `int` | да | — | нет | — |
| `offset` | `int` | да | — | нет | — |

#### MembershipFreezeReadSchema

Строка для GET /api/v1/memberships/{membership_id}/freezes и POST заморозки.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `id` | `UUID` | да | — | нет | — |
| `membership_id` | `UUID` | да | — | нет | — |
| `starts_at` | `datetime` | да | — | нет | — |
| `ends_at` | `datetime` | да | — | нет | — |
| `days_count` | `int` | да | — | нет | — |
| `created_at` | `datetime` | да | — | нет | — |

#### MembershipFreezeResultSchema

Ответ POST /api/v1/memberships/{membership_id}/freeze.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `membership` | `MembershipReadSchema` | да | — | нет | — |
| `freeze` | `MembershipFreezeReadSchema` | да | — | нет | — |

### app/schemas/payment.py

[Исходник](../../app/schemas/payment.py).

#### PaymentListSchema

Ответ GET /api/v1/payments/me.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `items` | `list[PaymentReadSchema]` | да | — | нет | — |
| `total` | `int` | да | — | нет | — |
| `limit` | `int` | да | — | нет | — |
| `offset` | `int` | да | — | нет | — |

#### PaymentReadSchema

Ответ GET /api/v1/payments/{payment_id}, элемент GET /api/v1/payments/me и вложенная модель покупки/возврата.

| Поле | Тип | Обязательное | Default | Nullable | Ограничения |
|---|---|---|---|---|---|
| `id` | `UUID` | да | — | нет | — |
| `membership_id` | `UUID` | да | — | нет | — |
| `operation` | `str` | да | — | нет | `purchase`, `refund` |
| `amount` | `Decimal` | да | — | нет | сериализация в JSON строкой |
| `method` | `str` | да | — | нет | `cash`, `card` |
| `status` | `str` | да | — | нет | `succeeded`, `failed` |
| `created_at` | `datetime` | да | — | нет | — |

### Примеры входа

| Схема | Корректно | Некорректно |
|---|---|---|
| LoginSchema | `{"email":"client@example.com","password":"FixturePass123!"}` (внутренняя DTO) | `{"email":"invalid","password":""}` |
| UserCreateSchema, TrainerAccountCreateSchema | `{"full_name":"  Test Client  ","email":"  CLIENT@example.com  ","password":"FixturePass123!"}` | Тот же JSON с `"role":"admin"` или паролем короче 8 символов |
| UserUpdateSchema | `{}`, `{"full_name":"New Name"}` | `{"full_name":null}`, `{"email":"new@example.com"}` |
| UserStatusUpdateSchema, MembershipPlanStatusSchema | `{"is_active":false}` | `{"is_active":"false"}` |
| MembershipPlanCreateSchema | `{"name":"Standard","duration_days":30,"visit_limit":12,"price":"4099.25"}` | То же тело с `"price":"4099.251"` либо `"duration_days":0` |
| MembershipPlanUpdateSchema | `{"description":null}`, `{"price":5000}` | `{"price":null}`, `{"visit_limit":"12"}` |
| MembershipPurchaseSchema | `{"plan_id":5,"payment_method":"card"}` | `{"plan_id":"5","payment_method":"wire"}`, также любая переданная клиентом цена |
| MembershipFreezeCreateSchema | `{"days_count":3}` | `{"days_count":0}` или `{"days_count":3,"starts_at":"2027-01-01T00:00:00Z"}` |
| MembershipRefundSchema | `{}` | `{"amount":"1.00"}` |


## 7. HTTP API

Источники — зарегистрированные обработчики и OpenAPI из `app.openapi()`. Реестр содержит 24 версионированные операции и два health check. Код результата берётся из фактической декларации. Некоторые ответы `401/403/404/409/503` не помечены в OpenAPI, поэтому Swagger показывает Undocumented и всё равно отображает реальный ответ.

Указывайте `Content-Type: application/json` для JSON и `application/x-www-form-urlencoded` для формы login. Защищённые операции используют заголовок `Authorization: Bearer <TEST_JWT>`; в примерах запросов ниже он подразумевается согласно строке доступа. Идентификаторы, пароль и данные ниже вымышленные. ID подставляются из фикстур и результатов API. Для разных примеров подразумевается подходящее исходное состояние (например, активный тариф для покупки и уже замороженный абонемент для образца истории).

### Общие ошибки для защищённых операций

| Условие | Исключение / источник | Код | Тело | Заголовок |
|---|---|---:|---|---|
| Нет Authorization или используется схема, отличная от Bearer | OAuth2PasswordBearer → HTTPException | 401 | `{"detail":"Not authenticated"}` | `WWW-Authenticate: Bearer` |
| Некорректный JWT, пустой Bearer, истёкший токен, неверный алгоритм/подпись, claims или отсутствующий пользователь по sub | InvalidTokenError или UserNotFoundError → HTTPException | 401 | `{"detail":"Invalid authentication token"}` | `WWW-Authenticate: Bearer` |
| JWT валиден, но пользователь неактивен | InactiveUserError как причина HTTPException | 403 | `{"detail":"Inactive account"}` | — |
| Роль отсутствует среди разрешённых | InsufficientPermissionsError как причина HTTPException | 403 | `{"detail":"Insufficient permissions"}` | — |

Примеры перед любым защищённым GET: запрос без заголовка даёт первую ошибку, `Authorization: Bearer invalid` даёт вторую. Для маршрутов с ролями запрос с JWT активной, но другой роли даёт четвёртую ошибку. Для 403 владелец ресурса в примерах обозначен отдельно. Не комбинируйте неправильный токен и неправильное тело для теста конкретной ветки: порядок разбора запроса и DI может изменить выбранную ошибку.

### Валидация и формат ошибок
Роутеры обычно возвращают `{"detail":"точное сообщение"}`. Стандартный 422 FastAPI — `{"detail":[...]}`, где элемент содержит `loc` (источник и имя поля), `type`, `msg` и `input`, а при некоторых ошибках `ctx`. Набор контекстных полей и порядок нескольких ошибок зависят от валидатора и установленных версий. Синтаксически неверный UUID даёт ошибку до вызова обработчика, а корректный UUID без строки может дать 404. При синтаксически сломанном JSON, например `{`, получен 422 с `type=json_invalid`, `loc=["body",1]`, `msg="JSON decode error"` и `ctx.error` с текстом парсера. Буквальный пример:

```http
POST /api/v1/auth/register
Content-Type: application/json

{"email":"audit-client@example.com","password":"FixturePass123!"}
```

```json
{"detail":[{"type":"missing","loc":["body","full_name"],"msg":"Field required","input":{"email":"audit-client@example.com","password":"FixturePass123!"}}]}
```

Это дефект отражения поля пароля. Интеграционное задание требует воспроизводить его только с тестовым значением. Ошибки диапазонов дат/цен и внутренняя LoginSchema дают `422` со строковым `detail`, а не массивом. Непредвиденная ошибка при обычном HTTP-запуске с debug=False по умолчанию приводит к `500` с текстом `Internal Server Error`. Неподдерживаемый метод для существующего URL возвращает `405 {"detail":"Method Not Allowed"}`.

### Общие query и path параметры

Параметры query можно пропустить. Если default не указан ниже, сервер использует `None` без фильтра. Пустое текстовое значение для числа, UUID и даты не равно отсутствию параметра.

| Параметр | Тип, default и ограничения |
|---|---|
| `limit`, `offset` | Целые, defaults 20 и 0, интервалы 1..100 и 0..2147483647. `total` — количество до limit/offset. |
| `user_id`, `membership_id`, `payment_id` в path | Обязательный UUID. `user_id` в административном query — необязательный UUID. |
| `plan_id` в path и query | Целое 1..9223372036854775807. В path обязательно, в административном query необязательно. В теле покупки используется strict int. |
| `search` | Строка без NUL. Для users ищет имя/email, для каталога — имя тарифа. Пробелы по краям удаляются репозиторием. Поиск без учёта регистра, `%` и `_` экранируются. |
| `role`, `is_active` | role: client/trainer/admin. is_active: query bool (например true/false), без strict-ограничения тела статуса. |
| `sort_by` у users | id, full_name, email, role, is_active, created_at (default). |
| `sort_by` у membership-plans | id (default), name, price, duration_days, visit_limit. |
| `sort_order` | asc/desc. Users: desc, каталог: asc. |
| `min_price`, `max_price` | Decimal ≥ 0 с максимумом 12 цифр и 2 дробными, включительные границы. `min_price > max_price` — отдельная ошибка. |
| `status` у memberships | active/frozen/exhausted/expired/cancelled, применяется к вычисленному значению. |
| `operation`, `status` у payments | purchase/refund и succeeded/failed соответственно. |
| Даты query | starts_from/to, expires_from/to, created_from/to — AwareDatetime с часовым поясом. Нижняя и верхняя границы включительны. В передаче URL знак плюс в offset TZ кодируется как %2B, проще использовать Z. |

### Реестр и примеры

#### GET /health

Доступность процесса. [`health`](../../app/main.py) → `—`.

**Доступ.** Открытый маршрут. Bearer не требуется. **Path:** нет. **Query:** нет. **Body и form:** отсутствуют.

```http
GET /health

```

**200**, response_model не задан, JSON-словарь из обработчика. Запросов к БД нет.

```json
{"status":"ok"}
```

GET под недоступной БД всё равно возвращает 200. Вызов POST на тот же URL → 405 Method Not Allowed.

#### GET /health/db

Подключение и роль в PostgreSQL. [`database_health`](../../app/main.py) → `engine.connect → SELECT current_user`.

**Доступ.** Открытый маршрут. Bearer не требуется. **Path:** нет. **Query:** нет. **Body и form:** отсутствуют.

```http
GET /health/db

```

**200**, response_model не задан, JSON-словарь из обработчика. Только чтение.

```json
{"status":"ok","database_user":"fitness_app"}
```

Недоступна БД: при HTTP-запуске с debug=False сервер возвращает 500, обычный текст Internal Server Error. Приложение не задаёт собственный JSON.

#### POST /api/v1/auth/register

Создаёт клиента. [`register_client`](../../app/routers/user.py) → `UserService.register_client`.

**Доступ.** Открытый маршрут. Bearer не требуется. **Path:** нет. **Query:** нет. **Body:** обязательная `UserCreateSchema`, поля и default — раздел 6.

```http
POST /api/v1/auth/register
Content-Type: application/json

{"full_name":"Audit Client","email":"audit-client@example.com","password":"FixturePass123!"}
```

**201**, `UserReadSchema`. INSERT users, Argon2id и role=client.

```json
{"id":"2fb827e7-5cef-469c-ad6d-abb876919145","full_name":"Audit Client","email":"audit-client@example.com","role":"client","is_active":true,"created_at":"2026-11-27T15:00:00Z"}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| Поле email повторяет существующий адрес после нормализации | UserAlreadyExistsError | 409 | `{"detail":"Email is already registered"}` |

Тело с role=admin или без full_name → стандартный 422.

#### POST /api/v1/auth/login

Получение JWT. [`login`](../../app/routers/auth.py) → `AuthService.login`.

**Доступ.** Открытый маршрут. Bearer не требуется. **Path:** нет. **Query:** нет. **Form:** `username` и `password` обязательные строки, проверки LoginSchema из раздела 6. `grant_type` необязателен (None), если передан, только `password`. `scope` — необязательная строка с default `""`, `client_id` и `client_secret` — необязательные строки с default None. Последние три параметра не используются сервисом.

```http
POST /api/v1/auth/login
Content-Type: application/x-www-form-urlencoded

grant_type=password&username=audit-client%40example.com&password=FixturePass123!
```

**200**, `TokenSchema`. Только чтение users, JWT выдаётся без записи.

```json
{"access_token":"<TEST_JWT>","token_type":"bearer"}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| Неверный пароль существующего пользователя или неизвестный email | InvalidCredentialsError | 401 | `{"detail":"Invalid email or password"}` |
| Правильный пароль, аккаунт неактивен | InactiveUserError | 403 | `{"detail":"Inactive account"}` |
| username=broken при непустом пароле, DTO LoginSchema отклоняет email | ValidationError в обработчике | 422 | `{"detail":"Invalid login form"}` |

Отсутствующее поле username/password, тело в JSON или grant_type=client_credentials дают стандартный 422. Для неверного пароля есть WWW-Authenticate: Bearer.

#### GET /api/v1/users/me

Прочитать текущего пользователя. [`get_me`](../../app/routers/user.py) → `UserService.get_user через get_current_user`.

**Доступ.** JWT, get_current_user. Активные client, trainer и admin. **Path:** нет. **Query:** нет. **Body и form:** отсутствуют.

```http
GET /api/v1/users/me

```

**200**, `UserReadSchema`. Только чтение users по sub.

```json
{"id":"2fb827e7-5cef-469c-ad6d-abb876919145","full_name":"Audit Client","email":"audit-client@example.com","role":"client","is_active":true,"created_at":"2026-11-27T15:00:00Z"}
```

Без Bearer → 401 Not authenticated. Неверный Bearer → 401 Invalid authentication token. Валидный JWT с отсутствующим sub в БД → та же ошибка.

#### PATCH /api/v1/users/me

Редактировать своё имя. [`update_me`](../../app/routers/user.py) → `UserService.update_current_user`.

**Доступ.** JWT, get_current_user. Активные client, trainer и admin. **Path:** нет. **Query:** нет. **Body:** обязательная `UserUpdateSchema`, поля и default — раздел 6.

```http
PATCH /api/v1/users/me
Content-Type: application/json

{"full_name":"Audit Edited"}
```

**200**, `UserReadSchema`. Меняется только users.full_name. {} оставляет поля прежними.

```json
{"id":"2fb827e7-5cef-469c-ad6d-abb876919145","full_name":"Audit Edited","email":"audit-client@example.com","role":"client","is_active":true,"created_at":"2026-11-27T15:00:00Z"}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| Пользователь исчез между DI и SELECT FOR UPDATE | UserNotFoundError | 404 | `{"detail":"User not found"}` |
| Аккаунт деактивирован перед блокировкой | InactiveUserError | 403 | `{"detail":"Inactive account"}` |

full_name=null, пробелы, NUL или переданный email → стандартный 422.

#### GET /api/v1/users

Список пользователей. [`get_users`](../../app/routers/user.py) → `UserService.get_users`.

**Доступ.** JWT, require_roles("admin"). Только активный администратор. **Path:** нет. **Query:** `role`, `is_active`, `search`, `limit`, `offset`, `sort_by`, `sort_order`. **Body и form:** отсутствуют.

```http
GET /api/v1/users?role=client&search=Audit&limit=1&offset=0

```

**200**, `UserListSchema`. Без записи.

```json
{"items":[{"id":"2fb827e7-5cef-469c-ad6d-abb876919145","full_name":"Audit Client","email":"audit-client@example.com","role":"client","is_active":true,"created_at":"2026-11-27T15:00:00Z"}],"total":1,"limit":1,"offset":0}
```
role=owner, limit=101, sort_by=password_hash → стандартный 422. Клиент → 403 Insufficient permissions.

#### POST /api/v1/users/trainers

Создать аккаунт тренера. [`create_trainer_account`](../../app/routers/user.py) → `UserService.create_trainer_account`.

**Доступ.** JWT, require_roles("admin"). Только активный администратор. **Path:** нет. **Query:** нет. **Body:** обязательная `TrainerAccountCreateSchema`, поля и default — раздел 6.

```http
POST /api/v1/users/trainers
Content-Type: application/json

{"full_name":"Audit Trainer","email":"audit-trainer@example.com","password":"FixturePass123!"}
```

**201**, `UserReadSchema`. INSERT users. Связанная строка trainers не создаётся.

```json
{"id":"2d91d77a-dc37-46a1-82fb-6409fa6720f2","full_name":"Audit Trainer","email":"audit-trainer@example.com","role":"trainer","is_active":true,"created_at":"2026-11-27T15:00:00Z"}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| Поле email повторяет существующий адрес после нормализации | UserAlreadyExistsError | 409 | `{"detail":"Email is already registered"}` |

Передать role или короткий пароль → стандартный 422.

#### GET /api/v1/users/{user_id}

Прочитать аккаунт по UUID. [`get_user`](../../app/routers/user.py) → `UserService.get_user`.

**Доступ.** JWT, require_roles("admin"). Только активный администратор. **Path:** `user_id`. **Query:** нет. **Body и form:** отсутствуют.

```http
GET /api/v1/users/2fb827e7-5cef-469c-ad6d-abb876919145

```

**200**, `UserReadSchema`. Без записи.

```json
{"id":"2fb827e7-5cef-469c-ad6d-abb876919145","full_name":"Audit Client","email":"audit-client@example.com","role":"client","is_active":true,"created_at":"2026-11-27T15:00:00Z"}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| user_id валиден, записи нет | UserNotFoundError | 404 | `{"detail":"User not found"}` |

user_id=bad → стандартный 422.

#### PATCH /api/v1/users/{user_id}/status

Изменить активность пользователя. [`update_user_status`](../../app/routers/user.py) → `UserService.update_user_status`.

**Доступ.** JWT, require_roles("admin"). Только активный администратор. **Path:** `user_id`. **Query:** нет. **Body:** обязательная `UserStatusUpdateSchema`, поля и default — раздел 6.

```http
PATCH /api/v1/users/2fb827e7-5cef-469c-ad6d-abb876919145/status
Content-Type: application/json

{"is_active":false}
```

**200**, `UserReadSchema`. Изменяется users.is_active. Старый JWT активного ранее клиента получает 403.

```json
{"id":"2fb827e7-5cef-469c-ad6d-abb876919145","full_name":"Audit Client","email":"audit-client@example.com","role":"client","is_active":false,"created_at":"2026-11-27T15:00:00Z"}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| user_id валиден, записи нет | UserNotFoundError | 404 | `{"detail":"User not found"}` |
| user_id равен UUID администратора A и is_active=false | SelfDeactivationError | 409 | `{"detail":"Administrators cannot deactivate their own account"}` |

Тело is_active='false' → стандартный 422.

#### GET /api/v1/membership-plans

Каталог с фильтрами. Admin видит обе активности. Client и trainer видят только активные. [`get_plans`](../../app/routers/membership_plan.py) → `MembershipPlanService.get_plans`.

**Доступ.** JWT, get_current_user. Активные client, trainer и admin. **Path:** нет. **Query:** `is_active`, `min_price`, `max_price`, `search`, `limit`, `offset`, `sort_by`, `sort_order`. **Body и form:** отсутствуют.

```http
GET /api/v1/membership-plans?min_price=4000.00&max_price=5000.00&sort_by=price&limit=1

```

**200**, `MembershipPlanListSchema`. Без записи.

```json
{"items":[{"id":5,"name":"Audit Standard","description":"12 group workouts","duration_days":30,"visit_limit":12,"freeze_days_limit":7,"price":"4099.25","is_active":true}],"total":1,"limit":1,"offset":0}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| min_price=6000&max_price=100 | HTTPException в роутере | 422 | `{"detail":"min_price exceeds max_price"}` |

min_price=-1, search с NUL, sort_order=other → стандартный 422. Для client is_active=false → 200 с пустой страницей.

#### POST /api/v1/membership-plans

Создать активный тариф. [`create_plan`](../../app/routers/membership_plan.py) → `MembershipPlanService.create_plan`.

**Доступ.** JWT, require_roles("admin"). Только активный администратор. **Path:** нет. **Query:** нет. **Body:** обязательная `MembershipPlanCreateSchema`, поля и default — раздел 6.

```http
POST /api/v1/membership-plans
Content-Type: application/json

{"name":"Audit Standard","description":"12 group workouts","duration_days":30,"visit_limit":12,"freeze_days_limit":7,"price":"4099.25"}
```

**201**, `MembershipPlanReadSchema`. INSERT membership_plans, is_active=True по умолчанию. Записи истории цены нет.

```json
{"id":5,"name":"Audit Standard","description":"12 group workouts","duration_days":30,"visit_limit":12,"freeze_days_limit":7,"price":"4099.25","is_active":true}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| Поле name повторяет имя другого тарифа после strip | MembershipPlanAlreadyExistsError | 409 | `{"detail":"Plan name is already in use"}` |

duration_days=0, visit_limit=0 или price=0 → стандартный 422.

#### GET /api/v1/membership-plans/{plan_id}

Прочитать тариф по ID. Неактивный видит admin. [`get_plan`](../../app/routers/membership_plan.py) → `MembershipPlanService.get_plan`.

**Доступ.** JWT, get_current_user. Активные client, trainer и admin. **Path:** `plan_id`. **Query:** нет. **Body и form:** отсутствуют.

```http
GET /api/v1/membership-plans/5

```

**200**, `MembershipPlanReadSchema`. Без записи.

```json
{"id":5,"name":"Audit Standard","description":"12 group workouts","duration_days":30,"visit_limit":12,"freeze_days_limit":7,"price":"4099.25","is_active":true}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| plan_id валиден, записи нет | MembershipPlanNotFoundError | 404 | `{"detail":"Membership plan not found"}` |
| Тариф неактивен, актор client/trainer | MembershipPlanInactiveError | 404 | `{"detail":"Membership plan not found"}` |

plan_id=0 → стандартный 422.

#### PATCH /api/v1/membership-plans/{plan_id}

Редактировать условия или цену. [`update_plan`](../../app/routers/membership_plan.py) → `MembershipPlanService.update_plan`.

**Доступ.** JWT, require_roles("admin"). Только активный администратор. **Path:** `plan_id`. **Query:** нет. **Body:** обязательная `MembershipPlanUpdateSchema`, поля и default — раздел 6.

```http
PATCH /api/v1/membership-plans/5
Content-Type: application/json

{"description":null,"visit_limit":14}
```

**200**, `MembershipPlanReadSchema`. UPDATE переданных полей. price изменяется только через функцию C. При равной цене записи истории нет. Купленные условия сохраняются.

```json
{"id":5,"name":"Audit Standard","description":null,"duration_days":30,"visit_limit":14,"freeze_days_limit":7,"price":"4099.25","is_active":true}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| plan_id валиден, записи нет | MembershipPlanNotFoundError | 404 | `{"detail":"Membership plan not found"}` |
| Поле name повторяет имя другого тарифа после strip | MembershipPlanAlreadyExistsError | 409 | `{"detail":"Plan name is already in use"}` |
| Другая цена в PATCH, функция C отсутствует или нет EXECUTE | PlanPriceHistoryUnavailableError | 503 | `{"detail":"Price history mechanism is unavailable"}` |

price=null → стандартный 422. Для 503 отправить {"price":"4500.00","description":"Changed"}, проверить откат обоих полей.

#### PATCH /api/v1/membership-plans/{plan_id}/status

Деактивировать или активировать тариф. [`update_plan_status`](../../app/routers/membership_plan.py) → `MembershipPlanService.update_plan_status`.

**Доступ.** JWT, require_roles("admin"). Только активный администратор. **Path:** `plan_id`. **Query:** нет. **Body:** обязательная `MembershipPlanStatusSchema`, поля и default — раздел 6.

```http
PATCH /api/v1/membership-plans/5/status
Content-Type: application/json

{"is_active":false}
```

**200**, `MembershipPlanReadSchema`. UPDATE membership_plans.is_active, без записи в историю и купленные абонементы.

```json
{"id":5,"name":"Audit Standard","description":"12 group workouts","duration_days":30,"visit_limit":12,"freeze_days_limit":7,"price":"4099.25","is_active":false}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| plan_id валиден, записи нет | MembershipPlanNotFoundError | 404 | `{"detail":"Membership plan not found"}` |

Отсутствующее is_active или числовое значение → стандартный 422.

#### GET /api/v1/membership-plans/{plan_id}/price-history

История цен тарифа, включая неактивный. [`get_price_history`](../../app/routers/membership_plan.py) → `MembershipPlanService.get_price_history`.

**Доступ.** JWT, require_roles("admin"). Только активный администратор. **Path:** `plan_id`. **Query:** `limit`, `offset`. **Body и form:** отсутствуют.
```http
GET /api/v1/membership-plans/5/price-history?limit=1&offset=0

```

**200**, `PlanPriceHistoryListSchema`. Без записи. Пустая история существующего тарифа возвращается как успешный результат.

```json
{"items":[],"total":0,"limit":1,"offset":0}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| plan_id валиден, записи нет | MembershipPlanNotFoundError | 404 | `{"detail":"Membership plan not found"}` |

offset=-1 → стандартный 422.

#### POST /api/v1/memberships/purchase

Купить абонемент по ID тарифа с имитацией платежа. [`purchase_membership`](../../app/routers/membership.py) → `MembershipService.purchase_membership`.

**Доступ.** JWT, require_roles("client"). Только активный клиент, владелец определяется по sub. **Path:** нет. **Query:** нет. **Body:** обязательная `MembershipPurchaseSchema`, поля и default — раздел 6.

```http
POST /api/v1/memberships/purchase
Content-Type: application/json

{"plan_id":5,"payment_method":"card"}
```

**201**, `MembershipPurchaseResultSchema`. Пример 201 относится к успешному вызову после интеграции C. В текущем срезе валидный запрос с ролью client доходит до 503 без записи.

```json
{"membership":{"id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","user_id":"2fb827e7-5cef-469c-ad6d-abb876919145","plan_id":5,"purchased_price":"4099.25","purchased_duration_days":30,"purchased_visit_limit":12,"purchased_freeze_days_limit":7,"visits_left":12,"starts_at":"2026-11-27T15:00:00Z","expires_at":"2026-12-27T15:00:00Z","status":"active","created_at":"2026-11-27T15:00:00Z"},"payment":{"id":"f27c9581-e586-4e49-9b86-fa399bf56003","membership_id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","operation":"purchase","amount":"4099.25","method":"card","status":"succeeded","created_at":"2026-11-27T15:00:00Z"}}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| Отсутствует функция C или EXECUTE | MembershipPurchaseUnavailableError | 503 | `{"detail":"Membership purchase mechanism is unavailable"}` |
| После C: роль/активность изменилась после HTTP-проверки | MembershipAccessDeniedError | 403 | `{"detail":"Only active clients can purchase"}` |
| После C: тариф отсутствует | MembershipPlanNotFoundError | 404 | `{"detail":"Membership plan not found"}` |
| После C: тариф неактивен | MembershipPlanInactiveError | 409 | `{"detail":"Membership plan is inactive"}` |
| После C: уже есть действующий абонемент | ActiveMembershipAlreadyExistsError | 409 | `{"detail":"A live membership already exists"}` |

plan_id=0, payment_method=wire, переданный user_id/price → стандартный 422. Trainer/admin → 403 Insufficient permissions.

#### GET /api/v1/memberships/me

История своего абонемента. [`get_user_memberships`](../../app/routers/membership.py) → `MembershipService.get_user_memberships`.

**Доступ.** JWT, require_roles("client"). Только активный клиент, владелец определяется по sub. **Path:** нет. **Query:** `status`, `limit`, `offset`. **Body и form:** отсутствуют.

```http
GET /api/v1/memberships/me?status=active&limit=20

```

**200**, `MembershipListSchema`. Без записи. status вычислен на момент запроса.

```json
{"items":[{"id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","user_id":"2fb827e7-5cef-469c-ad6d-abb876919145","plan_id":5,"purchased_price":"4099.25","purchased_duration_days":30,"purchased_visit_limit":12,"purchased_freeze_days_limit":7,"visits_left":12,"starts_at":"2026-11-27T15:00:00Z","expires_at":"2026-12-27T15:00:00Z","status":"active","created_at":"2026-11-27T15:00:00Z"}],"total":1,"limit":20,"offset":0}
```

status=unknown → стандартный 422. У нового клиента 200 с пустой страницей.

#### GET /api/v1/memberships/me/active

Показать текущий активный или замороженный абонемент. [`get_active_membership`](../../app/routers/membership.py) → `MembershipService.get_active_membership`.

**Доступ.** JWT, require_roles("client"). Только активный клиент, владелец определяется по sub. **Path:** нет. **Query:** нет. **Body и form:** отсутствуют.

```http
GET /api/v1/memberships/me/active

```

**200**, `MembershipReadSchema`. Без записи. Просроченный сохранённый active не выдаётся как текущий.

```json
{"id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","user_id":"2fb827e7-5cef-469c-ad6d-abb876919145","plan_id":5,"purchased_price":"4099.25","purchased_duration_days":30,"purchased_visit_limit":12,"purchased_freeze_days_limit":7,"visits_left":12,"starts_at":"2026-11-27T15:00:00Z","expires_at":"2026-12-27T15:00:00Z","status":"active","created_at":"2026-11-27T15:00:00Z"}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| Ни одного фактически действующего абонемента | MembershipNotFoundError | 404 | `{"detail":"No live membership"}` |

Admin и trainer получают 403. Query/path/body этого маршрута не предусмотрены.

#### GET /api/v1/memberships

Административный список абонементов. [`get_memberships`](../../app/routers/membership.py) → `MembershipService.get_memberships`.

**Доступ.** JWT, require_roles("admin"). Только активный администратор. **Path:** нет. **Query:** `user_id`, `plan_id`, `status`, `starts_from`, `starts_to`, `expires_from`, `expires_to`, `limit`, `offset`. **Body и form:** отсутствуют.

```http
GET /api/v1/memberships?user_id=2fb827e7-5cef-469c-ad6d-abb876919145&plan_id=5&status=active&limit=1

```

**200**, `MembershipListSchema`. Без записи.

```json
{"items":[{"id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","user_id":"2fb827e7-5cef-469c-ad6d-abb876919145","plan_id":5,"purchased_price":"4099.25","purchased_duration_days":30,"purchased_visit_limit":12,"purchased_freeze_days_limit":7,"visits_left":12,"starts_at":"2026-11-27T15:00:00Z","expires_at":"2026-12-27T15:00:00Z","status":"active","created_at":"2026-11-27T15:00:00Z"}],"total":1,"limit":1,"offset":0}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| starts_from > starts_to, напр. 2026-11-28T00:00:00Z > 2026-11-27T00:00:00Z | HTTPException в роутере | 422 | `{"detail":"starts_from exceeds starts_to"}` |
| expires_from > expires_to | HTTPException в роутере | 422 | `{"detail":"expires_from exceeds expires_to"}` |

Невалидный UUID, status=bad, дата без TZ или limit=0 → стандартный 422.

#### GET /api/v1/memberships/{membership_id}

Прочитать абонемент владельца или посмотреть как admin. [`get_membership`](../../app/routers/membership.py) → `MembershipService.get_membership`.

**Доступ.** JWT, get_current_user. Активный владелец ресурса либо admin. Тренер не получает доступа к чужим ресурсам. **Path:** `membership_id`. **Query:** нет. **Body и form:** отсутствуют.

```http
GET /api/v1/memberships/fdc588ba-55a0-4df5-b3bc-bd42587bc901

```

**200**, `MembershipReadSchema`. Без записи, вычисленный статус.

```json
{"id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","user_id":"2fb827e7-5cef-469c-ad6d-abb876919145","plan_id":5,"purchased_price":"4099.25","purchased_duration_days":30,"purchased_visit_limit":12,"purchased_freeze_days_limit":7,"visits_left":12,"starts_at":"2026-11-27T15:00:00Z","expires_at":"2026-12-27T15:00:00Z","status":"active","created_at":"2026-11-27T15:00:00Z"}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| membership_id валиден, записи нет | MembershipNotFoundError | 404 | `{"detail":"Membership not found"}` |
| Другой клиент или тренер запрашивает чужой UUID | MembershipAccessDeniedError | 403 | `{"detail":"Membership access denied"}` |

membership_id=bad → стандартный 422.

#### POST /api/v1/memberships/{membership_id}/freeze

Немедленно заморозить свой абонемент. [`freeze_membership`](../../app/routers/membership.py) → `MembershipService.freeze_membership`.

**Доступ.** JWT, require_roles("client") и проверка владельца в PostgreSQL. Admin и trainer отклоняются до вызова сервиса. **Path:** `membership_id`. **Query:** нет. **Body:** обязательная `MembershipFreezeCreateSchema`, поля и default — раздел 6.

```http
POST /api/v1/memberships/fdc588ba-55a0-4df5-b3bc-bd42587bc901/freeze
Content-Type: application/json

{"days_count":3}
```

**201**, `MembershipFreezeResultSchema`. INSERT membership_freezes, UPDATE memberships.status и expires_at. Остаток прежний.

```json
{"membership":{"id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","user_id":"2fb827e7-5cef-469c-ad6d-abb876919145","plan_id":5,"purchased_price":"4099.25","purchased_duration_days":30,"purchased_visit_limit":12,"purchased_freeze_days_limit":7,"visits_left":12,"starts_at":"2026-11-27T15:00:00Z","expires_at":"2026-12-30T15:00:00Z","status":"frozen","created_at":"2026-11-27T15:00:00Z"},"freeze":{"id":"c5f881e7-4a43-4dbc-ab23-52e54c555615","membership_id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","starts_at":"2026-11-28T12:00:00Z","ends_at":"2026-12-01T12:00:00Z","days_count":3,"created_at":"2026-11-28T12:00:00Z"}}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| membership_id валиден, записи нет | MembershipNotFoundError | 404 | `{"detail":"Membership not found"}` |
| Другой клиент или тренер запрашивает чужой UUID | MembershipAccessDeniedError | 403 | `{"detail":"Membership access denied"}` |
| Статус не допускает заморозку, срок истёк, осталось 0, период ещё не начался или EXCLUDE запретил пересечение | MembershipNotActiveError | 409 | `{"detail":"Membership is not active"}` |
| Сумма дней превысила лимит приобретения | MembershipFreezeLimitExceededError | 409 | `{"detail":"Freeze days limit exceeded"}` |
| Есть booked внутри интервала | MembershipFreezeBookingConflictError | 409 | `{"detail":"A booked class starts during the freeze"}` |
| Продление превышает поддерживаемую верхнюю дату | MembershipFreezePeriodError | 409 | `{"detail":"Freeze period is out of range"}` |
| PostgreSQL прервал транзакцию с 40001 или 40P01 | MembershipLifecycleRetryError | 503 | `{"detail":"Transaction was interrupted, try again"}` |

days_count=0 либо переданное starts_at → стандартный 422. Повтор немедленного запроса → 409 Membership is not active. Если SQL повторно проверяет роль и активность клиента после DI, отказ — 403 Membership access denied.

#### GET /api/v1/memberships/{membership_id}/freezes

Прочитать историю заморозок. [`get_membership_freezes`](../../app/routers/membership.py) → `MembershipService.get_membership_freezes`.

**Доступ.** JWT, get_current_user. Активный владелец ресурса либо admin. Тренер не получает доступа к чужим ресурсам. **Path:** `membership_id`. **Query:** `limit`, `offset`. **Body и form:** отсутствуют.

```http
GET /api/v1/memberships/fdc588ba-55a0-4df5-b3bc-bd42587bc901/freezes?limit=1&offset=0

```

**200**, `MembershipFreezeListSchema`. Без записи.

```json
{"items":[{"id":"c5f881e7-4a43-4dbc-ab23-52e54c555615","membership_id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","starts_at":"2026-11-28T12:00:00Z","ends_at":"2026-12-01T12:00:00Z","days_count":3,"created_at":"2026-11-28T12:00:00Z"}],"total":1,"limit":1,"offset":0}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| membership_id валиден, записи нет | MembershipNotFoundError | 404 | `{"detail":"Membership not found"}` |
| Другой клиент или тренер запрашивает чужой UUID | MembershipAccessDeniedError | 403 | `{"detail":"Membership access denied"}` |

limit=0 или некорректный UUID → стандартный 422.

#### POST /api/v1/memberships/{membership_id}/refund

Полный возврат с отменой абонемента. [`refund_membership`](../../app/routers/membership.py) → `MembershipService.refund_membership`.

**Доступ.** JWT, require_roles("admin"). Только активный администратор. **Path:** `membership_id`. **Query:** нет. **Body:** необязательная MembershipRefundSchema, default None. Принимает отсутствие тела, JSON null или {}, добавочные поля запрещены.

```http
POST /api/v1/memberships/fdc588ba-55a0-4df5-b3bc-bd42587bc901/refund
Content-Type: application/json

{}
```

**200**, `MembershipRefundResultSchema`. INSERT refund и UPDATE cancelled. Исходная покупка, заморозка и история сохраняются.

```json
{"membership":{"id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","user_id":"2fb827e7-5cef-469c-ad6d-abb876919145","plan_id":5,"purchased_price":"4099.25","purchased_duration_days":30,"purchased_visit_limit":12,"purchased_freeze_days_limit":7,"visits_left":12,"starts_at":"2026-11-27T15:00:00Z","expires_at":"2026-12-30T15:00:00Z","status":"cancelled","created_at":"2026-11-27T15:00:00Z"},"payment":{"id":"ed7e3393-18d5-4832-8349-39a3c04480e9","membership_id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","operation":"refund","amount":"4099.25","method":"card","status":"succeeded","created_at":"2026-11-28T12:15:00Z"}}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| membership_id валиден, записи нет | MembershipNotFoundError | 404 | `{"detail":"Membership not found"}` |
| Роль/активность admin изменилась после DI, либо меняется владелец цели | MembershipAccessDeniedError | 403 | `{"detail":"Membership access denied"}` |
| Отмена без возврата, booked, любой дебет, нет покупки либо её сумма не совпадает | MembershipRefundNotAllowedError | 409 | `{"detail":"Membership cannot be refunded"}` |
| Ранее есть успешный возврат либо конфликт его уникального индекса | MembershipAlreadyRefundedError | 409 | `{"detail":"Membership already refunded"}` |
| PostgreSQL прервал транзакцию с 40001 или 40P01 | MembershipLifecycleRetryError | 503 | `{"detail":"Transaction was interrupted, try again"}` |

Тело {"amount":"0.01"} или невалидный UUID → стандартный 422. Допустимы отсутствие тела, {} и JSON null.

#### GET /api/v1/payments/me

Страница своих платежей. [`get_user_payments`](../../app/routers/payment.py) → `PaymentService.get_user_payments`.

**Доступ.** JWT, require_roles("client"). Только активный клиент, владелец определяется по sub. **Path:** нет. **Query:** `operation`, `status`, `created_from`, `created_to`, `limit`, `offset`. **Body и form:** отсутствуют.

```http
GET /api/v1/payments/me?operation=purchase&status=succeeded&created_from=2026-11-27T00:00:00Z

```

**200**, `PaymentListSchema`. Без записи.

```json
{"items":[{"id":"f27c9581-e586-4e49-9b86-fa399bf56003","membership_id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","operation":"purchase","amount":"4099.25","method":"card","status":"succeeded","created_at":"2026-11-27T15:00:00Z"}],"total":1,"limit":20,"offset":0}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| created_from > created_to | HTTPException в роутере | 422 | `{"detail":"created_from exceeds created_to"}` |

status=active, operation=fee, дата без TZ или offset=-1 → стандартный 422. Без платежей — пустая страница 200.

#### GET /api/v1/payments/{payment_id}

Чтение платежа владельцем абонемента или admin. [`get_payment`](../../app/routers/payment.py) → `PaymentService.get_payment`.

**Доступ.** JWT, get_current_user. Активный владелец ресурса либо admin. Тренер не получает доступа к чужим ресурсам. **Path:** `payment_id`. **Query:** нет. **Body и form:** отсутствуют.

```http
GET /api/v1/payments/f27c9581-e586-4e49-9b86-fa399bf56003

```

**200**, `PaymentReadSchema`. Без записи.

```json
{"id":"f27c9581-e586-4e49-9b86-fa399bf56003","membership_id":"fdc588ba-55a0-4df5-b3bc-bd42587bc901","operation":"purchase","amount":"4099.25","method":"card","status":"succeeded","created_at":"2026-11-27T15:00:00Z"}
```

| Условие примера | Исключение | Код | Тело ответа |
|---|---|---:|---|
| payment_id валиден, записи нет | PaymentNotFoundError | 404 | `{"detail":"Payment not found"}` |
| Запрашивает не владелец, либо связанный абонемент отсутствует, actor не admin | PaymentAccessDeniedError | 403 | `{"detail":"Payment access denied"}` |

payment_id=bad → стандартный 422.



## 8. Исключения и SQLSTATE

Строковый `detail` ниже передаётся в JSON-объекте `{"detail":"…"}`. Если класс используется как причина HTTPException или преобразуется из DBAPIError, пометка отражает это. При чтении и записи незнакомые SQL-ошибки проходят наружу. Smart-check на UI кодов не заменяет проверку тела. Предметные классы не являются глобальными HTTP-обработчиками.

| Исключение | Файл | Условие / место | HTTP и detail |
|---|---|---|---|
| InvalidCredentialsError | app/exceptions/auth.py | AuthService, неизвестный email или неверный пароль | 401 `Invalid email or password`, WWW-Authenticate Bearer |
| InvalidTokenError | app/exceptions/auth.py | decode_access_token ловит PyJWTError, ValidationError, TypeError, ValueError | 401 `Invalid authentication token`, WWW-Authenticate Bearer |
| InactiveUserError | app/exceptions/auth.py | Верный пароль неактивного, защищённый запрос такого аккаунта, блокировка деактивированной строки при PATCH me | 403 `Inactive account` |
| InsufficientPermissionsError | app/exceptions/auth.py | Причина ошибки require_roles | 403 `Insufficient permissions` |
| UserNotFoundError | app/exceptions/user.py | UserService, отсутствует пользователь | 404 `User not found` в HTTP CRUD, 401 `Invalid authentication token` при поиске sub (Bearer) |
| UserAlreadyExistsError | app/exceptions/user.py | Предварительная проверка email или 23505 users_email_key | 409 `Email is already registered`. В create_admin это отдельный exit 1 |
| SelfDeactivationError | app/exceptions/user.py | Admin выключает собственный аккаунт | 409 `Administrators cannot deactivate their own account` |
| MembershipPlanNotFoundError | app/exceptions/membership_plan.py | Каталог/история при отсутствующем тарифе, покупка при FM102 после C | 404 `Membership plan not found` |
| MembershipPlanAlreadyExistsError | app/exceptions/membership_plan.py | Дубликат имени или 23505 membership_plans_name_key | 409 `Plan name is already in use` |
| MembershipPlanInactiveError | app/exceptions/membership_plan.py | Скрытый тариф или FM103 покупки после C | 404 `Membership plan not found` для каталога, 409 `Membership plan is inactive` для покупки |
| PlanPriceHistoryUnavailableError | app/exceptions/membership_plan.py | Проверка функции/EXECUTE перед сменой цены | 503 `Price history mechanism is unavailable` |
| MembershipNotFoundError | app/exceptions/membership.py | Отсутствие текущего или искомого ресурса, FM111 для lifecycle | 404 `No live membership` на /me/active, иначе 404 `Membership not found` |
| ActiveMembershipAlreadyExistsError | app/exceptions/membership.py | Покупка FM104 или точный конфликт уникального индекса | 409 `A live membership already exists` |
| MembershipAccessDeniedError | app/exceptions/membership.py | Чужой ресурс или FM112, покупка FM101 после C | 403 `Membership access denied`, в покупке `Only active clients can purchase` |
| MembershipPurchaseUnavailableError | app/exceptions/membership.py | Функция покупки или её EXECUTE отсутствуют | 503 `Membership purchase mechanism is unavailable` |
| MembershipLifecycleConflictError | app/exceptions/membership.py | Базовый класс lifecycle, текущие сценарии поднимают подклассы | 409 с атрибутом detail, базовое значение `Membership operation conflicts with current state` |
| MembershipNotActiveError | app/exceptions/membership.py | FM113 или 23P01 ex_freeze_overlap | 409 `Membership is not active` |
| MembershipFreezeLimitExceededError | app/exceptions/membership.py | FM114, превышен суммарный лимит | 409 `Freeze days limit exceeded` |
| MembershipFreezeBookingConflictError | app/exceptions/membership.py | FM115, занятие с booked начинается в интервале | 409 `A booked class starts during the freeze` |
| MembershipRefundNotAllowedError | app/exceptions/membership.py | FM116, отмена, booked, дебет, нет подходящего платежа | 409 `Membership cannot be refunded` |
| MembershipAlreadyRefundedError | app/exceptions/membership.py | FM117 или 23505 ux_successful_refund_per_membership | 409 `Membership already refunded` |
| MembershipFreezePeriodError | app/exceptions/membership.py | FM118, freeze уводит срок после верхней даты Python | 409 `Freeze period is out of range` |
| MembershipLifecycleRetryError | app/exceptions/membership.py | 40001 или 40P01 в freeze/refund | 503 `Transaction was interrupted, try again` |
| PaymentNotFoundError | app/exceptions/payment.py | Платёж не найден | 404 `Payment not found` |
| PaymentAccessDeniedError | app/exceptions/payment.py | Чужой либо отсутствующий связанный абонемент для не admin | 403 `Payment access denied` |
| AdminAlreadyExistsError | app/commands/create_admin.py | В БД уже есть любой admin | CLI exit 1, `An administrator already exists.`; HTTP нет |

### Ошибки фреймворка и транзакций

| Источник | Фактическое преобразование |
|---|---|
| Pydantic ValidationError / FastAPI RequestValidationError | Валидация path/query/JSON/form даёт структурный 422. Ошибка внутренней LoginSchema перехватывается как строковый `Invalid login form`. Ошибка response validation не превращается в 422. |
| 23505 UNIQUE | users_email_key и membership_plans_name_key преобразуются своими сервисами. При покупке распознаётся только ux_memberships_one_live_per_user. При возврате — ux_successful_refund_per_membership. Иные имена, в том числе ux_successful_purchase_per_membership, не маскируются. |
| 23514 CHECK, 23503 FOREIGN KEY | Предварительная проверка многих полей есть, но произвольные нарушения БД не переводятся в доменную ошибку. Выход из UoW откатывает незавершённую операцию. |
| 23P01 EXCLUDE | Только ex_freeze_overlap в lifecycle → MembershipNotActiveError. Прочие, в том числе ограничения расписания, здесь не обрабатываются. |
| 40P01 deadlock / 40001 serialization failure | Freeze/refund откатываются и выдают 503 с приглашением повторить. Автоматического retry нет. В прочих сервисах и служебной команде это необработанная ошибка. |
| 42501 insufficient privilege, прочие DBAPIError и IntegrityError | Не считаются конфликтом. Отсутствие EXECUTE для операций C обнаруживается отдельным запросом до вызова и переводится в 503. В других случаях HTTP 500 по умолчанию. |
| 22023 в SQL заморозке | Прямой вызов с null или days<1 отклоняет функция. HTTP-схема отсекает такие запросы раньше. Специального HTTP-мэппинга для 22023 нет. |
| FM101 / FM102 / FM103 / FM104 | Контракт C: не client/неактивен, нет тарифа, неактивный тариф, действующий абонемент. Python обработчики есть, поставка функции C отсутствует. |
| FM111…FM118 | Реальные ошибки lifecycle: нет строки, нет доступа, не active, лимит, бронь, нельзя вернуть, уже возвращён, дата вне диапазона. Мэппинг коды → предметные исключения указан выше. |
| RuntimeError / ошибки результата SQL | Сервис выбрасывает RuntimeError при несовпадении связей и полей, возвращённых SQL-функциями. `one()` / `scalar_one()` требуют ровно одну строку результата. До commit изменения откатываются. |
| Недоступна БД | Нет общего health error handler и проверки схемы. По HTTP при стандартном debug=False необработанная ошибка — 500 `Internal Server Error`. |

Подпись и время токена проверяются до поиска пользователя. Истёкший и изменённый токены намеренно дают одинаковый 401. Ни SQLSTATE, ни диагностические сообщения БД не являются схемой HTTP-ответа.

## 9. Бизнес-инварианты

| Правило | Где и чем обеспечено | Как проверить |
|---|---|---|
| Email уникален и нормализован | UserCreate/TrainerAccountCreate, UserService, UNIQUE users_email_key и ck_users_email_lowercase | Регистрация с пробелами и разным регистром, две конкурентные регистрации, одна запись и 409. |
| Роль и активность | CHECK users.role, DI по текущим данным, запрет role в теле. Сервер назначает client/trainer, admin создаёт CLI | Проверить роли, прямой SQL CHECK на тестовой БД, отключение пользователя со старым токеном, запрет собственной деактивации. |
| Принадлежность абонемента, платежа и заморозок | Session-зависимости, MembershipService/PaymentService. PostgreSQL повторяет проверку владельца для freeze. B-ссылки закреплены FK | Два пользователя и admin: чужой GET 403, admin 200, чужой freeze 403. Составной FK отбрасывает владельца не из указанного абонемента. |
| Одновременно не более одного live | Частичный UNIQUE сохранённых active/frozen. Read вычисляет состояние; изменение старого при покупке — ожидаемая работа C | На PG конфликт сохранённых live, затем после C два вызова через независимые подключения. Прежний просроченный active нужно актуализировать до новой покупки. |
| Купленные условия фиксированы | Поля purchased_* и price Numeric. Операции каталога не пишут memberships. Наполнение снимка в покупке ждёт C | Снять снимок, изменить/деактивировать тариф, сравнить все purchased_*. После C проверить фактическую цену и срок при покупке. |
| Успешный платёж соответствует цене | Раздельные partial UNIQUE по purchase/refund. PostgreSQL возврат берёт purchased_price и метод оригинала. Python проверяет переход/ответ | Сверить снимок и оплату, отдельно ошибки и параллельный возврат. При покупке — после C. |
| История цен атомарна и с автором | Схема, FK, CHECK и запрет прямого UPDATE price роли API. В штатных миграциях нет функции и триггера | Сейчас 503 и rollback всему PATCH при смене. После C проверить old/new, actor, повтор той же цены, rollback и конфликтующие операции. |
| Лимит заморозок и интервалы | SQL SUM(days_count) + запрос ≤ purchased_freeze_days_limit, excludes overlap, 24 часов/день, starts_at ≤ время < ends_at | С прошлой заморозкой изменить лимит тарифа и убедиться, что действует снимок. Проверить обе границы и запись вне интервала. |
| Срок и актуальный статус | membership_effective_status, CLI и GET без записи. CHECK располагает конец после начала. Равенство 24h*срок в покупке обеспечивает C | Истекающий active, окончание freeze при нуле и положительном остатке. CLI дважды. Без C можно проверить старое состояние через привилегированную тестовую фикстуру. |
| Возврат только неиспользованного без booked | SQL refund: admin, существование, раньше не cancelled, нет successful refund, успешный исходный платёж нужной суммы, нет дебета или booked. Дебет остаётся запретом после компенсации | Полный возврат, original purchase сохранён, повтор 409, нет первичного платежа, booked, debit и debit+credit → 409. |
| Согласованность visits_left и ledger | CHECK диапазона и ограничения журнала есть. Freeze/refund не меняют остаток. `visits_left = purchased_visit_limit + SUM(delta)` требует операций B | После C стартовый баланс. Для check-in, no-show и компенсации — после B. При SQL-фикстуре проверить статус и отказ возврата, не считать это проверкой B. |
| Атомарность и сохранение истории | Контекст UoW, PostgreSQL и частичные UNIQUE. Нет CRUD удаления исторических данных. Успешные записи freeze/refund и статус коммитятся вместе. | Принудить отказ UPDATE после INSERT в выделенной БД. Проверить отсутствие записи, прежний срок/статус и сохранённый purchase. Для price/purchase — после C. |
| Аудит событий | `audit_logs` имеет DDL, приложение пока не пишет записи | На отдельной БД измерить отсутствие записи для успешного lifecycle, после реализации принять минимум memberships и class_bookings. |

## 10. Транзакции и порядок блокировок
Общий протокол из утверждённых правил: `users → class_sessions → memberships → class_bookings → membership_usage`. В каждой таблице несколько строк захватывают по возрастанию PK. Известные ссылки можно прочитать до блокировки, затем нужно перепроверить их. Для заморозки и возврата чтение брони/usage происходит после блокировки владельца и абонемента. Эти функции не берут строки class_sessions/class_bookings для записи. Корректность против конкурирующего B требует общего lock order в обеих операциях.

| Сценарий | Фактически сегодня |
|---|---|
| Регистрация и новый тариф | Предварительный SELECT без row lock и уникальный индекс как арбитр гонки. Flush, commit в сервисе. |
| Профиль, активность пользователя | FOR UPDATE цели. Профиль перепроверяет активность. |
| PATCH тарифа, PATCH активности | FOR UPDATE тарифа. Смена суммы вызывает функцию C в той же сессии, если доступна. Без неё полный rollback. |
| Покупка | UoW ожидает, что C возьмёт пользователя, прежний live и строку тарифа FOR SHARE или строже, затем создаст пару строк. Самостоятельной Python-версии или установленной SQL-функции нет. |
| Заморозка | Неблокирующий поиск владельца → users FOR UPDATE и роль/активность → memberships FOR UPDATE и владелец → фактический статус, SUM и booked → INSERT/UPDATE. После возврата UUID сервис проверяет ответ и коммитит. |
| Возврат | Неблокирующий поиск владельца → users FOR UPDATE в порядке UUID для владельца и администратора → memberships FOR UPDATE → проверки оплаты, booked и debit → INSERT/UPDATE. Commit после валидации DTO. |
| Служебная синхронизация | Выборка без row locks, порядок UUID. По каждой подходящей строке отдельная транзакция: пользователь → абонемент → перепроверка → изменённый статус и commit. |
| GET и login | Без side effects и row locks. Страницы и count — два запроса в одной сессии. При конкурентных коммитах на обычном READ COMMITTED снимки этих запросов могут различаться, гарантии единого снимка нет. |
| CLI первого администратора | SHARE ROW EXCLUSIVE на users, проверка и INSERT admin. |

## 11. PostgreSQL

### Миграции и права

[Цепочка](../../migrations/versions/): `7bead0c75962 → a6e4a8d183c2 → 4d897a15f2ce → 1195fc61ba07 → 8ea642d39a10 → 0f6adb5932ca → a18f361dac92`.

| Ревизия или скрипт | Что устанавливает |
|---|---|
| [01_roles.sh](../../docker/postgres/init/01_roles.sh) | На пустом томе создаёт роли, выдаёт CONNECT и schema USAGE, разрешает CREATE мигратору, задаёт SELECT по умолчанию для таблиц, созданных fitness_migrator. Уже существующий том init-скрипт не прогоняет заново. |
| 7bead0c75962 | btree_gist и 15 таблиц с ключами, индексами и constraints. |
| a6e4a8d183c2 / 4d897a15f2ce | SELECT, INSERT на users. UPDATE на full_name, is_active. |
| 1195fc61ba07 / 8ea642d39a10 | INSERT столбцов name, description, duration_days, visit_limit, freeze_days_limit, price каталога. UPDATE обычных полей и is_active, кроме price. Явный SELECT membership_plans и plan_price_history, включая объекты иного владельца. |
| 0f6adb5932ca | Явный SELECT memberships, membership_freezes, payments. SQL расчёта статуса. |
| a18f361dac92 | SELECT нужных колонок class_bookings, class_sessions и membership_usage, EXECUTE функций lifecycle. |

У `fitness_app` нет прав INSERT/UPDATE/DELETE для memberships, membership_freezes и payments в стандартном развёртывании. Также нет права менять цену через прямой UPDATE, писать plan_price_history или удалять пользователей. У роли владельца права шире. ORM-методы прямой записи membership/freeze существуют для привилегированной сессии и фикстур. Те же права не предполагаются для API с `fitness_app`. Команды владельца должны использовать правильный DSN. Дефолтные права SELECT распространяются только на объекты мигратора. Фрагменты явно выдаваемых прав нужны, например, для локальной БД с владельцем fitness_admin. Downgrade `8ea642d39a10` оставляет права чтения, downgrade `0f6adb5932ca` снимает функцию, сохраняя выданные права чтения.

### Таблицы, ограничения и индексы

FK по умолчанию в перечисленных связях настроены как RESTRICT, исключения SET NULL для авторов указаны явно. Кроме таблицы ниже, PK и UNIQUE создают индекс PostgreSQL автоматически. Расписание и учёт посещений имеют DDL без прикладного API B.

| Таблица | Ключевые CHECK/FK/UNIQUE/EXCLUDE | Дополнительные индексы |
|---|---|---|
| users | UUID PK, UNIQUE email, lower(email), CHECK роли. | users_email_key (UNIQUE) |
| membership_plans | bigint identity, UNIQUE name, положительные срок/посещения/цена, лимит заморозки ≥0. | membership_plans_name_key (UNIQUE) |
| memberships | UUID PK, FK user/plan, UNIQUE(id,user_id). Положительные снимки цены/длительности/посещений, лимит freeze ≥0. expires_at>starts_at, остаток 0..purchased_visit_limit, CHECK статуса. | ix_memberships_user_history(user_id, starts_at DESC), ux_memberships_one_live_per_user(user_id) WHERE status IN ('active','frozen') |
| membership_freezes | UUID PK, FK membership. Положительное число дней, end>start, end=start+days*24 hours. GiST ex_freeze_overlap: одинаковый membership_id и пересечение tstzrange [). | ix_freezes_membership_time(membership_id, starts_at) |
| payments | UUID PK, FK membership, сумма >0, CHECK purchase/refund, cash/card, succeeded/failed. | ix_payments_created_status(created_at,status), ux_successful_purchase_per_membership и ux_successful_refund_per_membership на membership_id с предикатом соответствующего operation и status='succeeded' |
| plan_price_history | bigint identity, FK plan, nullable FK changed_by SET NULL. old_price/new_price >0 и разные. | Индекса по plan_id в текущих миграциях нет |
| trainers, trainer_specializations | trainers PK/FK user_id, стаж ≥0. Пара trainer_id/class_type_id — PK специализации с FK. | Индексы ключей |
| class_types, rooms | bigint identity, уникальные имена, длительность/вместимость положительны. | Индексы ключей |
| class_sessions | UUID PK, FK trainer/type/room и составной FK специализации. Полуоткрытые EXCLUDE ex_trainer_session_overlap и ex_room_session_overlap, кроме cancelled. starts<ends, capacity>0, CHECK статуса. | ix_sessions_start_status(starts_at,status) |
| class_bookings | UUID PK, составной FK владельца fk_booking_owned_membership, FK session/user, UNIQUE(id,membership_id). cancelled_at заполнен только для cancelled/cancelled_by_club. CHECK статуса. | ix_bookings_membership_status, ix_bookings_session_status, ux_active_booking_per_user_session для booked/attended/no_show |
| membership_usage | UUID PK, составной FK брони и абонемента и отдельные FK. delta ±1, причина согласована с направлением и наличием ссылки. UNIQUE(booking_id,reason), UNIQUE(compensates_usage_id) с self-FK. Сам FK не доказывает, что компенсируется дебет той же брони и абонемента. | ix_usage_membership_time, ux_usage_one_debit_per_booking при delta=-1 |
| visits | UUID PK, уникальный booking_id с FK, FK checked_in_by к users. Требование attended остаётся за операцией B. | Индексы ключей |
| audit_logs | bigint identity, CHECK operation INSERT/UPDATE/DELETE, JSONB old_data/new_data, nullable changed_by SET NULL. | ix_audit_table_record_time(table_name,record_id,changed_at DESC) |

### Серверные функции и триггеры

Каталоги новой аудиторской PostgreSQL на Alembic head подтвердили шесть следующих функций и отсутствие пользовательских триггеров (`NOT tgisinternal`). Системные триггеры FK PostgreSQL существуют отдельно.

| Имя в public и аргументы | Реализация |
|---|---|
| `membership_effective_status(memberships,timestamptz) → text` | SQL STABLE, права вызывающего: cancelled → expired при expires_at≤as_of → frozen при заморозке на полуинтервале → exhausted при visits_left=0 → active. Сам вычислитель не блокирует строки и не пишет. По началу действия дополнительно фильтрует поиск live. |
| `count_membership_bookings(uuid) → bigint` | SQL STABLE, число booked. |
| `membership_has_bookings_during(uuid,timestamptz,timestamptz) → boolean` | SQL STABLE, JOIN занятия, starts_at в [p_start,p_end). |
| `membership_has_visit_debit(uuid) → boolean` | SQL STABLE, любой delta=-1. |
| `freeze_membership(uuid,uuid,integer) → uuid` | PL/pgSQL SECURITY DEFINER, client/membership/days. Блокировки и вставка с обновлением. Изменяемый expires_at не выходит за поддерживаемую дату year 9999. |
| `refund_membership(uuid,uuid) → uuid` | PL/pgSQL SECURITY DEFINER, admin/membership. Сохраняет оплату, пишет полную сумму возврата и cancelled. |

Функции закрепляют `search_path = pg_catalog, pg_temp` и явные схемы таблиц, EXECUTE отозван у PUBLIC и выдан `fitness_app`. Функции записи работают в транзакции UoW без самостоятельного commit. Идентификаторы акторов передаются из проверенного JWT. Подключение B должно использовать общий порядок блокировок.
**Предусмотрено, но отсутствует:** `public.change_membership_plan_price(bigint,numeric,uuid)` и триггер записи истории цен, `public.purchase_membership(uuid,bigint,text)` с парой UUID результата, функции/триггеры записи audit_logs, API B для залов/занятий/броней, check-in/no-show/компенсация, проверки cross-table вместимости и резервов. Функции цены и покупки названы в Python как ожидаемые точки интеграции, а не как установленный SQL. PostgreSQL-владелец может обновить цену напрямую без формирования истории при текущем DDL. Роль API такого UPDATE сделать не может.

## 12. Известные ограничения и расхождения

| ID | Факт и ожидаемое правило | Проверка / ответственный |
|---|---|---|
| GAP-C01 | В штатной миграции нет покупки, хотя контракт требует атомарного создания membership и payment. Валидный client получает 503, тогда как планируемый код успеха 201. | Каталоги и pytest подтвердили отсутствие. C + A после интеграции. |
| GAP-C02 | Нет функции и триггера истории цен. PATCH с реально другой ценой сейчас выдаёт 503, изменение привилегированной ролью могло бы обойти запись истории. | Проверить после миграции C, включая прямой UPDATE вне обычного API. |
| BUG-001 | Есть DDL audit_logs. События изменения memberships и class_bookings, предусмотренные бизнес-правилами, пока не записываются ни SQL-триггером, ни прикладным кодом. | Каталоги чистой мигрированной БД и код. Нужен кейс с реальным изменением и audit old/new/actor, C с A/B. |
| BUG-002 | Стандартная ошибка 422 при регистрации может вернуть открытый пароль в detail[].input, если отсутствует другое обязательное поле. Это противоречит ожидаемому отсутствию секретов в ответе. repr=False в DTO относится только к repr. | Воспроизведено с тестовым значением на FastAPI 0.162.7, Pydantic 2.14.3. Продолжить проверку create trainer и form с другими ошибками. A. |
| GAP-B01 | FK и ограничения расписания существуют. Резерв мест, заморозка как запрет новой брони, взаимные перегоны с B, списания/компенсация и межтабличные инварианты не реализованы в B. | Протокол с фикстурой SQL проверен для freeze/refund. Сквозная интеграция остаётся за B с A. |
| RISK-001 | Расчёт effective_status не учитывает будущий starts_at сам по себе. GET live добавляет проверку starts_at, GET по ID и список получают чистый результат функции. Под будущий/неконсистентный импорт возможна разница между history status и live. | Проверить управляемой фикстурой, определить допустимость импорта. Текущая покупка предполагает немедленный старт. |
| RISK-002 | Раздельные SELECT items/total могут увидеть разные снимки при конкурентных изменениях. Версионирования тела/снимка страницы нет. | Проверять только если контракт команды требует согласованного снимка между запросами. |
| RISK-003 | Неизвестные ошибки БД, в том числе события 40P01/40001 вне lifecycle, остаются 500. `/health/db` подтверждает подключение, но не права каждой операции или версию схемы. | Проверить события на выделенной БД и принять требуемое поведение отдельно. |
| RISK-004 | Права fitness_app на INSERT users шире выбора публичного клиента. Публичный POST жёстко назначает client. Защита от произвольной роли в HTTP есть, отдельной SQL-функции регистрации с ограничением роли нет. | Подтвердить ограничение DTO/HTTP и документировать разницу с полномочиями SQL-роли. |

Тестовый прогон аудита: локально **60 passed, 65 skipped** без PostgreSQL. В новом Compose-проекте `fitness-backend-audit` с PostgreSQL 17 и Alembic head **111 passed, 14 skipped, 0 failed**. 11 пропусков ждут покупку C, 3 — историю цен. При запуске показаны предупреждения о pytest-asyncio default scope и TestClient/httpx. Результат аудита не включает выполнение будущих тестов из задания C.
