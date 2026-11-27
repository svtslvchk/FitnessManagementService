# Этап 5C.0. Независимое тестирование backend

## 1. Задача и критерии

Проверьте Fitness Management Service на срезе `feature/membership-lifecycle`, commit `52306e66b797ed85674c345c4b498250393dd8ed`, от 27.11.2026. Сохраните собственные результаты, версии Python, PostgreSQL и библиотек, список миграций и точный hash повторного прогона. Базовые правила закреплены в [правилах v1](../database/fitness_rules_v1_audited.md), подробный интерфейс — в [контрактах backend](../api/backend_contracts.md). Это задание содержит порядок действий, данные и ожидания для самостоятельного прогона.

Проверьте все **26 HTTP-операций**, роли и принадлежность, основные инварианты, commit/rollback и конкурентные операции. Сохраните действующие корректные тесты и добавляйте сценарии только там, где их нет или утверждения неполные. По расхождениям оформляйте дефект и передавайте ответственному. Изменения предметной реализации, ORM и рабочих миграций в задачи проверки не входят.

Распределение:

| Метка | Что делать |
|---|---|
| Сейчас | Воспроизвести на чистой схеме с Alembic head. |
| Дефект | Зафиксировать ожидаемое правило и фактический ответ отдельно. До исправления не превращать отклонение в ожидаемое корректное поведение приложения. |
| После C | Позитивные и конкурентные сценарии выполняются после установки реальной SQL-функции покупки или функции с триггером истории цен. До установки проверить `503` и отсутствие изменений. |
| После B | Сквозные операции бронирования, посещений, no-show и компенсации ждут реального B. Для проверок A допустимы корректные SQL-фикстуры, которые не подменяют B. |

**Базовый прогон аудита:** 125 собранных случаев с параметризацией. Локально без БД 60 passed, 65 skipped. В новом PostgreSQL 17 с миграциями — 111 passed, 14 skipped, 0 failed. 11 ждут функцию покупки, 3 — механизм истории цен. Предупреждения: pytest-asyncio default fixture loop scope и TestClient/httpx. Результат аудита относится только к существующим тестам.

## 2. Окружение и данные

1. Работайте из корня проекта в Bash/WSL. Скопируйте `.env.test.example` в отдельную `.env.test`, задайте тестовые `TEST_POSTGRES_PASSWORD`, `TEST_APP_DB_PASSWORD` и `TEST_MIGRATOR_DB_PASSWORD`. Значения для DSN должны быть URL-совместимыми либо корректно экранированными. `compose.test.yaml` выставляет два URL. `DATABASE_URL` — `fitness_migrator` для Alembic/фикстур. `TEST_DATABASE_URL` — `fitness_app` для API в `fitness_test`. Убедитесь, что оба DSN ведут на один тестовый хост, порт и БД. `conftest.py` отклоняет имя без суффикса `_test` и роль API, отличную от `fitness_app`. Общий owner guard есть в `tests/membership_cases.py`, часть старых фикстур проверяет только суффикс. Поэтому не экспортируйте URL рабочей БД в тестовый процесс.
2. Создайте отдельный проект Compose. Вариант ниже использует Compose с поддержкой `!reset`, убирает порт 5434 из публикации и не мешает другому PostgreSQL. При свободном 5434 допустимо использовать тот же `-p fitness-5c0-local` без overlay.
3. Поднимайте схему только миграциями. Не заменяйте PostgreSQL на SQLite и не используйте `Base.metadata.create_all` вместо Alembic. Проверяйте роль через `/health/db`, номер ревизии через `alembic current` и наличие функций через `pg_proc`/ `to_regprocedure`. Рабочий head на срезе — `a18f361dac92`.

```bash
audit_compose() {
  printf 'services:\n  test_db:\n    ports: !reset []\n' |
    docker compose -p fitness-5c0-local --env-file .env.test -f compose.test.yaml -f - "$@"
}
audit_compose run --build --rm test_runner alembic upgrade head
audit_compose run --rm test_runner alembic current
audit_compose run --rm test_runner python -m pytest --collect-only -q -p no:cacheprovider
audit_compose run --rm test_runner python -m pytest -q -rs -p no:cacheprovider
audit_compose run --rm test_runner python -m pytest -q -p no:cacheprovider tests/test_membership_lifecycle_concurrency.py
```

Unit без интеграций: `env -u TEST_DATABASE_URL venv/bin/python -m pytest -q -p no:cacheprovider` после установки `requirements-dev.txt`. При использовании TestClient тесты с ошибкой приложения запускайте с `raise_server_exceptions=False`, если проверяете фактический HTTP 500. `conftest.py` генерирует JWT-секрет для процесса, выставляет переменные приложения из TEST_DATABASE_URL и подменяет engine с NullPool, чтобы не делить pooled connections между loop-ами TestClient/pytest.

4. Фикстуры ниже используйте заново для каждой операции изменения. Тестовые email/имена создавайте с `uuid4().hex`, если прогон повторяется. Для ролей можно зарегистрировать через HTTP и подготовить admin/trainer под владельцем БД или использовать `seed_user(role=...)`. Хеш `unused` из fixtures не предназначен для логина. Для проверки реального login регистрируйте с тестовым паролем, для остальных тестов берите `headers_for(user_id)` или `create_access_token` с тестовым секретом. Перед ручным переключением в Swagger используйте Authorize → Logout → нужный email в username, затем сверяйте ID и роль в `GET /api/v1/users/me`.
5. Тесты обычно оставляют строки в выделенном томе. Уникальные данные уменьшают влияние повторных запусков, но свежая БД обязательна для теста первого admin и полезна для итогового прогона. Фикстуры для искусственных CHECK удаляют ограничения в finally. Для очистки **своего одноразового проекта** выполните `audit_compose down --volumes` после проверки имени проекта. Для сохранения тома используйте `audit_compose stop test_db`. Рабочий PostgreSQL проекта не останавливайте и не очищайте.

### Набор входных данных

| Имя | Значение / подготовка |
|---|---|
| C1 и C2 | Два новых активных клиента с разными UUID. Шаблон регистрации ниже. |
| A / T / X | Активные admin и trainer, неактивный клиент с ранее выданным JWT. Положительные тесты используют активные записи. Admin первого запуска — CLI через TTY, если в БД ещё нет admin. |
| P1 и P2 | Активный план Standard и неактивный план с отличающимся именем. P2 можно выключить PATCH под admin. При выборе цены для поиска используйте 4099.25, 5000.00 и точные границы. |
| M / O1 | Активный абонемент C1 для P1 и его исходная успешная оплата O1. На этапе без C используйте `seed_membership(..., payment=True)`. Предусловия: 30 дней, 12 посещений, 7 дней заморозки, price=4099.25, метод card. В refund- и freeze-сценариях используйте отдельные новые M. |
| M-exp / M-frozen / M-empty | Сохранённый active с уже прошедшим expires_at, frozen с реальным интервалом и active с visits_left=0 соответственно. Для конца freeze используйте прошедший ends_at при ещё действующем сроке. Фиксируйте UTC-момент, избегайте ожиданий на стеновых часах. |
| B-in / B-out | `tests/lifecycle_cases.py` создаёт trainer, специальность, зал, тип и занятие. `seed_booking` создаёт booked с session.starts_at внутри периода либо строго за пределом. Для границы используйте `has_booked_in_period` с известным timestamp. |
| D / K | Один ledger debit -1 на attended/no_show бронь той же пары membership/booking. K — плюс 1 admin_correction, ссылающийся на D. Не удалять D и сохранять баланс истории. |
| Missing | Корректный UUID без строки, например `00000000-0000-4000-8000-000000000001` после проверки, либо положительный неиспользованный bigint plan_id. Для сравнения `bad` как UUID и plan_id=0 проверяют 422, не 404. |

Данные для Swagger или TestClient, пароли вымышленные:

```json
{"full_name":"Audit Client One","email":"audit-client-one@example.com","password":"FixturePass123!"}
```

```json
{"full_name":"Audit Client Two","email":"audit-client-two@example.com","password":"FixturePass123!"}
```

```json
{"name":"Audit Standard","description":"12 sessions","duration_days":30,"visit_limit":12,"freeze_days_limit":7,"price":"4099.25"}
```

Login — форма `username=audit-client-one@example.com&password=FixturePass123!&grant_type=password`, а не JSON. Purchase body после подстановки существующего числового ID: `{"plan_id":5,"payment_method":"card"}`. Freeze: `{"days_count":3}`. Refund: `{}`. Для локального Swagger с отдельным dev-томом можно использовать `tests/fixtures/lifecycle_swagger_seed.sql` и тестовый email `swagger-lifecycle-client@example.com` после регистрации. Передайте переменные psql `client_email` и `plan_id` и скрипт по stdin. Он выдаёт membership_id и payment_id. В автоматических тестах используйте fixtures в `*_test`.

Рекомендуется дополнительный профиль с владельцем таблиц `fitness_admin` на **другом новом тестовом томе**. Через override меняется только DSN владельца у test_runner, а TEST_DATABASE_URL остаётся от fitness_app. Это выявляет зависимость от default SELECT мигратора. Не переносите туда тест ожидания SELECT на всех таблицах B без проверки ACL и не используйте его неудачу как доказательство ошибки конкретного маршрута A.

## 3. Существующее покрытие и что дополнить

Условные интеграции сейчас централизованы в helpers тестов. При наличии только ORM, фикстуры реальных таблиц подтверждают обработку A или ограничение БД, а не реализацию сценария B.

| Компонент | Существующие файлы и покрытие | Пробел / задача C |
|---|---|---|
| Health | `test_health.py` (Unit HTTP smoke), `test_database.py` (PG с fitness_app). | Изолированный сбой БД, /health работает без БД, /health/db не проверяет миграции. |
| ORM и DDL | `test_models.py` (Unit metadata/компиляция SQL, PK, типы, FK, EXCLUDE, индексы, mappers). | Реальные негативные INSERT на PG для FK, CHECK и EXCLUDE. Проверить SQLSTATE, rollback и отсутствие обходящих прав. |
| Пользователи и UoW | `test_user_unit.py` (Unit/mock, Argon2, схемы, repo flush, UoW commit/rollback, конфликт), `test_user_integration.py` (PG, роль, регистрация, UoW, две регистрации). | Повтор auth в живом запросе при реальной деактивации покрыт отдельным API-тестом. Дополнить управляемый барьер именно перед INSERT и проверку секретов в ошибках. |
| Пользовательский HTTP | `test_user_api.py` (PG, список, фильтры, /me, роль, UUID 404, статус, trainer без профиля, повторный bootstrap). | CLI первый admin на совершенно пустой БД, точные payload ошибок и ротация роли на основных маршрутах. |
| JWT и auth | `test_jwt.py` (Unit claims, подпись, настройки), `test_auth_service.py` (Unit mock), `test_auth_dependencies.py` (Unit TestClient и DI), `test_auth_api.py` (Unit overrides и PG login→me), `test_authorization.py` (Unit role probe и PG смена роли). | Различить 422 формы и LoginSchema, реальное тело inactive/WWW-Authenticate, тест только своего токена и отсутствие секретов в validation body. Расширить все endpoint согласно матрице. |
| Каталог и цена | `test_membership_plan_repository.py` (PG UoW и запрет прямых изменений), `test_membership_plan_service.py` (Unit схемы и PG duplicate/race и условные price rollback/chain), `test_membership_plan_api.py` (PG/HTTP CRUD, фильтрация, ACL, 503 и снимок, после C история). | Негативные границы min/max и доказательство audit прямого привилегированного UPDATE после C. Реальный автор и отсутствие дублей расширить вместо дублирования условных тестов. |
| Чтение абонементов и операция покупки | `test_membership_repository.py` (PG права, статус, интервалы, rollback sync), `test_membership_service.py` (Unit SQLSTATE и условная PG покупка), `test_membership_api.py` (PG read/deny/422/503 и условная 201), `test_membership_concurrency.py` (условная PG гонка). | Докрутить проверки конкретных code/detail всех веток, границ времени и lock order после C. Покупка+возврат нового сценария пока нет. |
| Платежи | `test_payment_service.py` (PG принадлежность, фильтры, пагинация и purchase lookup), HTTP проверки в `test_membership_api.py` и `test_membership_refund.py`. | Ошибочная фильтрация, неверный UUID, неверный токен, закрытие интервала дат, сортировка равных created_at. |
| Заморозки | `test_membership_freeze.py` (PG/HTTP 201, история, ACL, 422, статусы, snapshot freeze limit, B-in/B-out, rollback). | Точные сообщения 409 в каждом HTTP-сценарии, отсутствие записи аудита, патологический период FM118, искусственный EXCLUDE event только для проверки exact mapping. |
| Возврат | `test_membership_refund.py` (PG/HTTP полная сумма, сохраняется purchase, ACL/422, запреты при booked/debit/compensated/cancelled, rollback). | Исходный платёж неправильной суммы, сохранение freeze после возврата и точные временные 503. Включить payment.method=cash с изолированной валидной фикстурой. |
| Жизненный цикл и гонки | `test_membership_status.py` и `test_membership_lifecycle_concurrency.py` (PG: idempotent CLI, права, дубли, гонки против SQL-фикстуры booking, условная покупка после sync). | Boot CLI как процесс, два sync worker или изменение статуса после сканирования, обратные порядки гонок. После B реальные booking/check-in/compensation. |
| События аудита | Покрытия операционной записи нет. | BUG-001: воспроизвести отсутствие audit row, после поставки интеграция old/new/actor и rollback. |

Помощники: `conftest.py`, `membership_cases.py`, `lifecycle_cases.py` и `fixtures/lifecycle_swagger_seed.sql`. Последний — ручная локальная подготовка, не автоматический тест.

## 4. Формат кейса

Для каждого сценария фиксируйте: **ID, название, приоритет** (High/Medium/Low), **тип** (Unit/Integration/Concurrency), **компонент, точную функцию или endpoint, предусловия, вход, действия, ожидаемый результат, HTTP, сообщение, состояние БД, рекомендуемый файл**. Если сценарий уже покрыт, добавьте только указанный вариант или недостающий assert. Матрицы ниже используют общие предусловия и ответы по кодам. При переносе в кейс их нужно подставить. Для Unit HTTP и состояние PostgreSQL — «не применимо», если не сказано иначе.

В HTTP-кейсах `422V` означает Pydantic/FastAPI `{"detail":[...]}` с проверкой `loc` и `type`, не точного текста, зависящего от закреплённых версий. Строковый 422 явно приведён в сценарии. Остальные перечисленные сообщения сверяются буквально с `{"detail":"…"}`. В неизвестных случаях сравнивайте с исходниками и пишите дефект, не выдумывайте новый текст ошибки.


## 5. Матрица доступа и интеграционные HTTP-кейсы

При матрице все акторы активны, данные валидны и нужные записи подготовлены. «Свой» означает совпадающий owner. Тренер не получает права на чужой ресурс. На owner-маршрутах формально допускается любой активный владелец, значит тренер с историческим абонементом после смены роли тоже может прочитать свой абонемент, историю его заморозок и платежи по ID. Freeze требует именно client. На публичных маршрутах JWT игнорируется.

| Endpoint | Без JWT | Client | Trainer | Admin |
|---|---:|---|---|---|
| `GET /health` | 200 | 200 | 200 | 200 |
| `GET /health/db` | 200 | 200 | 200 | 200 |
| `POST /api/v1/auth/register` | 201 | 201 | 201 | 201 |
| `POST /api/v1/auth/login` | 200 | 200 | 200 | 200 |
| `GET /api/v1/users/me` | 401 | 200 | 200 | 200 |
| `PATCH /api/v1/users/me` | 401 | 200 | 200 | 200 |
| `GET /api/v1/users` | 401 | 403 | 403 | 200 |
| `POST /api/v1/users/trainers` | 401 | 403 | 403 | 201 |
| `GET /api/v1/users/{user_id}` | 401 | 403 | 403 | 200 |
| `PATCH /api/v1/users/{user_id}/status` | 401 | 403 | 403 | 200 |
| `GET /api/v1/membership-plans` | 401 | 200 | 200 | 200 |
| `POST /api/v1/membership-plans` | 401 | 403 | 403 | 201 |
| `GET /api/v1/membership-plans/{plan_id}` | 401 | 200 | 200 | 200 |
| `PATCH /api/v1/membership-plans/{plan_id}` | 401 | 403 | 403 | 200 |
| `PATCH /api/v1/membership-plans/{plan_id}/status` | 401 | 403 | 403 | 200 |
| `GET /api/v1/membership-plans/{plan_id}/price-history` | 401 | 403 | 403 | 200 |
| `POST /api/v1/memberships/purchase` | 401 | 503 сейчас / 201 после C | 403 | 403 |
| `GET /api/v1/memberships/me` | 401 | 200 | 403 | 403 |
| `GET /api/v1/memberships/me/active` | 401 | 200 | 403 | 403 |
| `GET /api/v1/memberships` | 401 | 403 | 403 | 200 |
| `GET /api/v1/memberships/{membership_id}` | 401 | 200 свой / 403 чужой | 200 свой / 403 чужой | 200 |
| `POST /api/v1/memberships/{membership_id}/freeze` | 401 | 201 свой / 403 чужой | 403 | 403 |
| `GET /api/v1/memberships/{membership_id}/freezes` | 401 | 200 свой / 403 чужой | 200 свой / 403 чужой | 200 |
| `POST /api/v1/memberships/{membership_id}/refund` | 401 | 403 | 403 | 200 |
| `GET /api/v1/payments/me` | 401 | 200 | 403 | 403 |
| `GET /api/v1/payments/{payment_id}` | 401 | 200 свой / 403 чужой | 200 свой / 403 чужой | 200 |

Общие негативные ветки **каждой защищённой строки**:
- Без заголовка или не Bearer — 401 `Not authenticated`, с повреждённым, просроченным, неверно подписанным, пустым Bearer или несуществующим sub — 401 `Invalid authentication token`. В обоих случаях `WWW-Authenticate: Bearer`. Под X со старым действительным JWT — 403 `Inactive account`, под неподходящей ролью — 403 `Insufficient permissions`. При неверном owner применяются отдельные сообщения.
- Для ошибки меняйте одну переменную за раз. Неподдержанный ID, роль или токен проверяйте с корректным телом. Запрос 4xx/503 не должен менять таблицы. Для GET проверяйте отсутствие UPDATE статуса, даже если API отображает вычисленный статус.
- Для страницы проверьте `items`, `total`, `limit`, `offset`, отсутствие чужих строк и правильный порядок. Для записи проверяйте состояние отдельной сессией после ответа. Для DTO проверяйте точные поля ответа, типы ID, время с часовым поясом, денежные значения строкой.

Каждый следующий кейс — **Integration**. Endpoint — одновременно тестируемая функция HTTP и компонент. связанные источники и полный JSON ответа находятся в контрактах. HTTP-код и сообщение приведены в графе результата. К общим отрицательным вариантам применяйте матрицу выше и уточнения конкретного кейса.

| ID, приоритет и название | Endpoint | Предусловия | Вход и действия | Ожидаемый результат и HTTP | Состояние из отдельной сессии / что дополнить | Файл |
|---|---|---|---|---|---|---|
| API-01 · Low · Health | `GET /health` | Процесс запущен, БД может быть недоступна | GET без заголовков. В отдельном прогоне подменить engine только в health/db | 200 {"status":"ok"}. POST → 405 Method Not Allowed | Ноль обращений к БД. Дополнить проверку независимости от engine | `test_health.py` |
| API-02 · High · DB Health | `GET /health/db` | Роль API fitness_app, чистая PG | GET на нормальном подключении. Затем адрес недоступной БД или mock engine.connect с ошибкой подключения | 200 и database_user=fitness_app. Сбой → HTTP 500, обычный текст Internal Server Error | Только SELECT current_user. Добавить отрицательную ветку, рабочую БД не отключать | `test_database.py` |
| API-03 · High · Регистрация клиента | `POST /api/v1/auth/register` | Новый email C1 | Тело регистрации из §2, затем тот же email в верхнем регистре и с пробелами. Убрать full_name при наличии тестового пароля и отдельно передать role=admin | 201 UserReadSchema, role=client, нормализованный email. Дубль 409 Email is already registered. Поле role и missing → 422V. При missing проверить BUG-002 | Ровно одна строка users, пароль Argon2id и verify, секреты отсутствуют в DTO успеха. Для BUG-002 ожидаемое правило — нет пароля в 422 | `test_user_integration.py, test_user_unit.py, test_user_api.py` |
| API-04 · High · OAuth2 login | `POST /api/v1/auth/login` | C1 с реальным тестовым паролем, X неактивен | Сначала валидная форма §2. Затем неверный пароль, неизвестный email, X с правильным, username=broken, JSON вместо формы, missing password и grant_type=client_credentials | 200 token_type=bearer, sub=C1. 401 Invalid email or password и WWW-Authenticate: Bearer. X → 403 Inactive account. broken → строковый 422 Invalid login form. JSON/missing/неверный grant → 422V | Нет записи и обновления полей. Дополнить утверждения по detail и grant_type | `test_auth_api.py` |
| API-05 · High · Своя карточка | `GET /api/v1/users/me` | JWT C1, A, T, X, удалённый или случайный sub | GET для каждого JWT. Сверить ID с sub, проверить X и отсутствующий sub | 200 только активному и правильный ID. X 403 Inactive account. Отсутствующий sub 401 Invalid authentication token и Bearer | Сравнить user до/после, поля password/password_hash отсутствуют | `test_auth_api.py, test_auth_dependencies.py` |
| API-06 · High · Редактирование имени | `PATCH /api/v1/users/me` | C1 активен | PATCH {"full_name":"  Audit Edited  "}, затем {}, full_name=null, full_name из пробелов или поле email, role, id | 200 имя Audit Edited, пустой PATCH 200 с прежними данными. Неподдержанные поля/значения → 422V | Изменена только одна колонка full_name владельца. Потеря активности перед FOR UPDATE → 403 Inactive account. Добавить управляемую гонку без дублирования обычного PATCH | `test_user_api.py` |
| API-07 · Medium · Список пользователей | `GET /api/v1/users` | A и несколько users с одинаковым именем, разным email/ролью/активностью | GET role=client&search=Audit&limit=1&offset=0, следующий offset. Строки с % literal, sort_by=full_name, затем limit=101 и sort_by=password_hash | 200 items/total до limit, стабильный tie-break id ASC. Ошибочные query → 422V. Client и trainer → 403 Insufficient permissions | Только чтение. Уже проверенное не дублировать, дополнить отрицательные роли и значения по необходимости | `test_user_api.py` |
| API-08 · High · Аккаунт тренера | `POST /api/v1/users/trainers` | A и новый адрес T | POST тела регистрации с full_name=Audit Trainer, email audit-trainer@example.com, затем повтор и role в теле. C1/T пытаются создать | 201 UserReadSchema, trainer. повтор 409 Email is already registered, role в теле 422V, C1/T → 403 Insufficient permissions | Ровно одна строка users, профиль trainers не создаётся. Дополнить 422 body без раскрытия пароля по BUG-002 | `test_user_api.py` |
| API-09 · Medium · Пользователь по UUID | `GET /api/v1/users/{user_id}` | A, C1, Missing | GET зарегистрированного UUID, UUID Missing, значение bad, а также тот же маршрут под C1 и T | 200 точные поля C1. Missing → 404 User not found, bad → 422V, C1/T → 403 Insufficient permissions | Нет записи. Дополнить проверку синтаксиса UUID и T | `test_user_api.py` |
| API-10 · High · Активность пользователя | `PATCH /api/v1/users/{user_id}/status` | A и C1 с ранее выданным JWT | PATCH C1 {"is_active":false} → проверить старый JWT → реактивировать. затем попытаться отключить A своим токеном, Missing и is_active="false" | 200 false/true. Старый JWT активного ранее C1 → 403 Inactive account пока аккаунт выключен, 200 после реактивации если токен не истёк. A сам себе → 409 Administrators cannot deactivate their own account. Missing 404 User not found. Строка 422V | Меняется только is_active цели. Ошибочные попытки не меняют состояние | `test_user_api.py` |
| API-11 · Medium · Каталог тарифов | `GET /api/v1/membership-plans` | P1/P2, равные цены пары P, A/C1/T | GET с min_price=4099.25&max_price=5000.00&limit=1&offset=0&sort_by=price, менять offset и роли. Перевернуть цены или min_price=-1 | 200 включительные границы, total до страницы, tie-break id. A видит оба состояния, C1/T только active. is_active=false для C1/T → пусто. Перевёрнутый диапазон 422 min_price exceeds max_price, минус 422V | Нет изменений. Дополнить точные граничные значения и роль T | `test_membership_plan_api.py` |
| API-12 · High · Создание тарифа | `POST /api/v1/membership-plans` | A, новое имя | POST тела §2, повтор того же имени с пробелами и варианты price=0, duration_days=0, visit_limit=0. C1/T пытаются создать | 201, активен, цена строкой, default freeze=0 при пропуске. Дубль 409 Plan name is already in use, невалидные поля 422V, C1/T → 403 Insufficient permissions | Одна запись каталога, история пуста. Сохранять существующий тест с числовой ценой 5000 | `test_membership_plan_api.py` |
| API-13 · Medium · Тариф по ID | `GET /api/v1/membership-plans/{plan_id}` | P1, P2, Missing и роли | GET P1/P2 под C1/T/A, затем Missing и 0 | P1 200, P2 200 у A и 404 Membership plan not found у C1/T. Missing 404 с тем же текстом, 0 → 422V | Только чтение | `test_membership_plan_api.py` |
| API-14 · High · PATCH тарифа | `PATCH /api/v1/membership-plans/{plan_id}` | A, P1/P2, M с исходным снимком | PATCH {"description":null,"visit_limit":14}, затем {}, равную цену, другое имя P2, Missing, price=null, смену цены вместе с description | 200 для обычной правки/той же цены, дубль 409 Plan name is already in use, Missing 404 Membership plan not found, null 422V. Без C другая цена 503 Price history mechanism is unavailable, с C 200 | Снимок M неизменен. 503 откатывает и description. После C проверить запись old/new/actor и отсутствие строки при повторе той же цены | `test_membership_plan_api.py, test_membership_plan_service.py` |
| API-15 · High · Деактивация тарифа | `PATCH /api/v1/membership-plans/{plan_id}/status` | A, P1 и M | PATCH статуса {"is_active":false}, GET каталога/карточки под C1/T и A, реактивация, Missing и {} | 200 для изменений, C1/T скрытый тариф 404 Membership plan not found. Missing 404, {} → 422V, не admin → 403 Insufficient permissions | Меняется membership_plans.is_active, snapshot M и история цены сохранены | `test_membership_plan_api.py` |
| API-16 · High · История цены | `GET /api/v1/membership-plans/{plan_id}/price-history` | A и существующий тариф, для положительных записей можно использовать реальную миграцию C либо тестовую SQL-фикстуру | GET limit=1, offset=0 и 1, проверить Missing/offset=-1 и C1/T | 200 для тарифа с пустой либо заполненной историей, порядок changed_at DESC/id DESC. Missing 404 Membership plan not found, offset=-1 → 422V, C1/T → 403 Insufficient permissions | Только чтение. Запись аудита цены — отдельно после C | `test_membership_plan_api.py, test_membership_plan_service.py` |
| API-17 · High · Покупка | `POST /api/v1/memberships/purchase` | C1 без живого абонемента, P1, P2, Missing, роль A/T | POST тела §2. Под A/T повторить, вариант plan_id=0, method=wire, переданный user_id. После C проверить P2, Missing, повтор и покупку с устаревшим старым M-exp/M-empty | Сейчас 503 Membership purchase mechanism is unavailable. После C 201 MembershipPurchaseResultSchema, P2 → 409 Membership plan is inactive, Missing 404 Membership plan not found, live → 409 A live membership already exists. Неверный ввод → 422V, A/T → 403 Insufficient permissions | Сейчас 0 новых строк. После C одна пара membership+payment, снимок и срок 720h, остаток 12, прежний просроченный/исчерпанный статус пересчитан | `test_membership_api.py, test_membership_service.py` |
| API-18 · Medium · История клиента | `GET /api/v1/memberships/me` | Два исторических абонемента C1, C2 без строк | GET под C1 status=expired&limit=1, offset=1. Под C2 пусто, под A/T запрет. status=bad и limit=0 | 200, total совпадает со всем личным фильтром, выдача по created_at DESC/id DESC. C2 200 пусто, A/T 403 Insufficient permissions, неверный query 422V | Ноль обновлений даже если вычисленный статус отличается от сохранённого | `test_membership_api.py, test_membership_repository.py` |
| API-19 · High · Текущий абонемент | `GET /api/v1/memberships/me/active` | C1 с M-frozen, C2 с M-exp либо без строк | GET под владельцем и под C2/A/T. Отдельно граница starts_at (включена) и expires_at (исключена) репозиторным as_of | 200 frozen для C1. Без действующего 404 No live membership. A/T → 403 Insufficient permissions | Сохранённый статус не меняется. Границы добавлять только поверх существующего status test | `test_membership_api.py, test_membership_repository.py` |
| API-20 · Medium · Админский список абонементов | `GET /api/v1/memberships` | A, M и M-exp разных owners/тарифов | GET user_id=C1&plan_id=P1&status=active и границы starts_from/expires_to. Перевёрнутые starts_from/to и expires_from/to, TZ отсутствует, C1/T | 200 под A, совпадает с фильтрами и total. Инверсия 422 starts_from exceeds starts_to или expires_from exceeds expires_to. Неверная дата 422V, C1/T → 403 Insufficient permissions | Без записи. Дополнить вторую ошибку диапазона | `test_membership_api.py` |
| API-21 · High · Абонемент по UUID | `GET /api/v1/memberships/{membership_id}` | M принадлежит C1, C2/T нет таких прав | GET по id M от C1/C2/T/A, Missing и bad | 200 C1/A, C2/T 403 Membership access denied. Missing 404 Membership not found, bad 422V | Без записи. Проверить целиком снимки и даты, не только ID | `test_membership_api.py` |
| API-22 · High · Заморозка | `POST /api/v1/memberships/{membership_id}/freeze` | C1 владеет новым M, 12/7, вариант 1 день ранее и B-in/B-out | POST {"days_count":3}. повтор, превышение лимита на другой фикстуре, B-in, M-exp/M-empty/cancelled, чужой UUID, Missing, дни 0 и starts_at в теле | 201 и frozen/72 часа, повтор или не активен 409 Membership is not active, лимит 409 Freeze days limit exceeded, B-in 409 A booked class starts during the freeze. C2 403 Membership access denied, A/T 403 Insufficient permissions, Missing 404 Membership not found, validation 422V | Одна запись freezes и +72h срока без изменения visits_left. B-out сохраняется. Любой отказ — 0 изменений | `test_membership_freeze.py` |
| API-23 · Medium · История заморозок | `GET /api/v1/memberships/{membership_id}/freezes` | Две заморозки M без пересечения, C1 владелец, A, C2 | GET limit=1/offset=0 и 1, затем offset за total, C2, Missing и limit=0 | 200 порядок starts_at DESC/id DESC, total 2, C2 403 Membership access denied, Missing 404 Membership not found, limit=0 → 422V | Только чтение | `test_membership_freeze.py` |
| API-24 · High · Возврат | `POST /api/v1/memberships/{membership_id}/refund` | A, M с O1, отдельные fixtures B-in/D/D+K или без подходящей оплаты | POST {} и отдельно без тела на другом M. Повтор, чужая роль, Missing, amount в теле. Проверить booked и два варианта дебета | 200 cancelled и refund succeeded на исходную сумму и метод. 409 Membership already refunded при повторе. Неподходящий M 409 Membership cannot be refunded. Client/trainer → 403 Insufficient permissions, Missing 404 Membership not found, amount → 422V | Purchase O1 сохранён, одна новая оплата refund, посещения и заморозки не удалены. Не-success не меняет ничего | `test_membership_refund.py` |
| API-25 · Medium · Свои платежи | `GET /api/v1/payments/me` | O1 и refund C1, чужая оплата C2 | GET operation=refund&status=succeeded и created_from/to с TZ. Проверить limit/offset, инверсию, invalid statuses и A/T | 200 свои записи и корректный total, инверсия 422 created_from exceeds created_to, неправильный query 422V. A/T → 403 Insufficient permissions | Без записи. Добавить тест равных created_at и ошибку диапазона | `test_membership_api.py, test_payment_service.py, test_membership_refund.py` |
| API-26 · High · Платёж по UUID | `GET /api/v1/payments/{payment_id}` | O1 принадлежит через M клиенту C1 | GET id O1 под C1/C2/T/A, Missing и bad | 200 C1/A, C2/T 403 Payment access denied, Missing 404 Payment not found, bad 422V | Без записи, схема PaymentReadSchema и сумма строкой | `test_membership_api.py, test_payment_service.py` |


## 6. Unit-кейсы и проверка вспомогательных функций

HTTP и БД в этих кейсах неприменимы, если прямо не указано иначе. Используйте существующие FakeUow/AsyncMock, не создавайте параллельный набор для уже покрытых входов.

| ID, приоритет, тип | Компонент / функция | Предусловия и mocks | Вход и действия | Результат / исключение | Файл |
|---|---|---|---|---|---|
| U-01 High Unit | core.jwt / create_access_token, decode_access_token | Тестовый секрет, детерминированный UTC для пограничного времени | Использовать имеющийся тест валидной подписи/claims. Дополнить exp на границе и валидно подписанный токен с лишним claim role. | Валидный токен содержит только требуемые поля. На границе срока и у лишнего claim → InvalidTokenError. Без чтения БД. | test_jwt.py |
| U-02 Medium Unit | core.config / Settings | .env отключён, monkeypatch окружения | Кроме существующих тестов добавить секрет на 31/32 байта (проверять длину UTF-8), пробельный секрет, issuer/audience пустые. | Настройки 32 байта принимаются. Остальные отклоняются ValidationError. | test_jwt.py |
| U-03 Medium Unit | core.security / hash_password, verify_password | Настоящий argon2-cffi, пароль-фикстура | Два раза хешировать один пароль, проверить оба, затем неверный пароль и мусор вместо хеша. | Два разных Argon2id хеша с солью. verify True для обоих, False для остальных. Не замерять время и не привязываться к параметрам тарифа хеша. | test_user_unit.py |
| U-04 High Unit | AuthService.authenticate_user / login | FakeUow и существующие FakeUsers, spy verify_password | Неизвестный email и неверный пароль, неактивный с неверным и правильным паролем. Изменяем role в БД-муляже. | verify вызван с запасным хешем при неизвестном email. Одинаковый InvalidCredentialsError до проверки активности, InactiveUserError только после верного пароля. Commit не вызван. Токен не содержит role. | test_auth_service.py |
| U-05 High Unit | get_current_user, require_roles | TestClient с override get_user_service, активная/неактивная строка | Проверить отсутствующий и неверный Bearer, пустой Bearer, sub которого нет, смену роли, nested Depends. | Тела и заголовки согласно §5. Для invalid токена не ищем БД, для общих Depends не дублируем lookup. Расширить существующие asserts, не копировать probe. | test_auth_dependencies.py, test_authorization.py |
| U-06 Medium Unit | UserCreate/Update/Status. MembershipPlanCreate/Update/Status | Без БД | full_name min/max после trim и NUL. PATCH {}, null, description=null. Числовые строки в strict-болях/целых, Decimal 4099.251, 10000000000.00, 5000. | ValidationError для неверных типов и пределов. Для 5000 Decimal с двумя дробными разрядами. PATCH не изменяет поле из model_dump(exclude_unset=True), если оно отсутствует. | test_user_unit.py, test_membership_plan_service.py |
| U-07 Medium Unit | MembershipPurchaseSchema, MembershipFreezeCreateSchema, MembershipRefundSchema | Без БД | plan_id 1/max bigint/0/выше. days_count 1/0/true. refund {}. явная amount, client_id или даты. | Валидные формы принимаются, остальные ValidationError. Optional body = отдельный HTTP-слой, модель refund имеет 0 полей. Дополнить имеющиеся HTTP-тесты граничными числами. | test_membership_service.py, test_membership_freeze.py, test_membership_refund.py |
| U-08 High Unit | UserService, MembershipPlanService и MembershipService, преобразование DBAPIError | FakeUow, AsyncMock, исключение с orig.sqlstate и constraint_name, commit spy | Проверить только точные имена users_email_key, membership_plans_name_key, ux_memberships_one_live_per_user и ux_successful_refund_per_membership. lifecycle 23P01/ex_freeze_overlap, 40P01, 40001, иное CHECK, FK и уникальный индекс. | Предметный класс только по известным именам. Неизвестный оригинал пробрасывается, commit не вызван. 40P01/40001 дают MembershipLifecycleRetryError только в freeze/refund. Существующую параметризацию покупки расширить, мэппинг freeze/refund добавить в их файлы. | test_user_unit.py, test_membership_plan_service.py, test_membership_service.py, test_membership_freeze.py, test_membership_refund.py |
| U-09 High Unit | MembershipService.purchase_membership / freeze_membership / refund_membership | FakeUow с AsyncMock репозитория SQL, данные ответа через ORM-муляж, spy commit | Реальная часть C недоступна, отдельно смоделировать контракт. Для покупки вернуть чужой membership_id или amount другого платежа. Для freeze/возврата вернуть некорректную связанную строку. | RuntimeError, commit не вызван. Успешная DTO интерпретируется без повторного вызова SQL. Это проверка Python-границы, не тест атомарности PostgreSQL. | test_membership_service.py, test_membership_freeze.py, test_membership_refund.py |
| U-10 Medium Unit | MembershipService.synchronize_statuses | UoW spy | batch_size=0 и 1001, предельные 1 и 1000 через пустую страницу | ValueError с диапазоном для неверного. При пустых кандидатах 0, без записи. | test_membership_status.py |
Под «целыми» в U-06 понимаются duration_days, visit_limit и freeze_days_limit. Для схематической валидации полные типы и уже проверенные сценарии приведены в контрактах и §3.

## 7. Бизнес-сценарии и границы транзакций

Тип каждого — **Integration**, если отдельно не указан иной. Состояние до и после считывайте отдельной сессией от той, что пишет. Любая искусственная ошибка ставится только на новой одноразовой БД и снимается в finally. Для fixture-only SQL вызывайте сессию владельца. Тестируемое API всегда должно работать от fitness_app.

| ID, приоритет и компонент | Предусловия и функция | Вход и порядок действий | Успех или отказ, состояние после | Файл |
|---|---|---|---|---|
| TX-01 High User/Plan | Нет строки email/name. UserService.register_client / MembershipPlanService.create_plan | Успех через сервис, затем другой случай с ошибкой после flush до commit (например, rollback из исключения внутри UoW). | Успех виден другой сессии, ровно одна запись. До commit отдельная сессия её не видит. После отказа строки нет. Уже имеющийся UoW rollback расширить сравнением скалярных данных вместо нового дубля. | test_user_integration.py, test_membership_plan_repository.py |
| TX-02 High Price (после C) | Есть P1 за 4099.25, пустая история, A активен. update_plan | Изменить на 4500.00. Сверить авторство, вторично выставить ту же цену. В отдельной транзакции вызвать функцию цены, затем бросить ошибку до commit. | Успех 200 и ровно одна запись old/new/changed_by, повтор без записи. Ошибка сохраняет прежнюю цену и историю. Сейчас любой отличающийся PATCH 503 и полный rollback, в том числе description. | test_membership_plan_api.py, test_membership_plan_service.py |
| TX-03 High Purchase (после C) | Активный план, C1 без live. MembershipService.purchase_membership | В успешном запросе прочитать purchased_*, 720 часов, платёж. Ошибку платежа принудить временным CHECK на известную сумму (существующий тест). | После commit есть один active и успешная purchase. После ошибки нет ни membership, ни payment для нового клиента, даже если успели INSERT membership. Проверить, что прежний pending/stale переход, если он был частью этой транзакции, также откатился. | test_membership_service.py |
| TX-04 High Freeze | Активный M, исходный срок/остаток, пустая история. freeze_membership | Успех на 3 дня либо искусственный CHECK, запрещающий frozen только этому M, после того как функция вставляет freeze. | Успех 201, одна строка freeze и +72h, остаток прежний. Ошибка CHECK 23514, rollback вставки и срока/статуса. Укрепить имеющийся тест проверкой остатков в обеих сессиях. | test_membership_freeze.py |
| TX-05 High Refund | M и один успешный purchase. refund_membership | Успех либо CHECK, запрещающий cancelled только этому M после INSERT refund. | Успех 200, один refund, cancelled, purchase сохранён. Ошибка CHECK 23514: исходный платёж сохранён, refund отсутствует, статус прежний. | test_membership_refund.py |
| TX-06 Medium Lifecycle | M-exp, M-empty, окончание freeze и M-cancelled. synchronize_statuses / CLI | Сохранённые live-кандидаты, batch_size=1, повтор. Отдельно изменить состояние после чтения кандидата и до lock, проверить перепроверку. | Только нужные status меняются, cancelled неизменен, второй запуск даёт 0 при стабильном времени. На ошибке отдельной транзакции ранее завершённые строки остаются обработанными. | test_membership_status.py |
| TX-07 High Bootstrap | Чистая БД без admin, другой отдельный fixture с уже занятым email. create_first_admin | Запустить CLI в TTY с вымышленным паролем, либо функцию с owner DSN для проверки транзакции. Повтор и запуск под fitness_app. | Одна запись admin с хешем. Повтор exit 1 «An administrator already exists.», занятый email при пустом списке admins exit 1 «Email is already registered.». Некорректный DB-actor отказ без записи. Не использовать уже наполненный тестами том. | test_user_api.py |
| TX-08 High DDL | Фикстуры для искусственных FK, CHECK и EXCLUDE | Под владельцем в savepoint либо раздельной транзакции создать несовместимые user_id/membership_id брони, неверный остаток и пересекающиеся freezes, отдельно проверить users.role. | SQLSTATE 23503 для составного FK, 23514 для CHECK, 23P01 для EXCLUDE. После rollback ничего не сохранено. Роль fitness_app отказывается от прямого INSERT/UPDATE lifecycle с 42501. | test_postgres_constraints.py (создать отдельный PG-модуль) |
| TX-09 High Audit (дефект, затем C) | Активный M, таблица audit_logs. Успешная freeze/refund | Зафиксировать число строк before, вызвать операцию, найти событие по record_id/table_name. | Ожидается audit изменения memberships с old/new и актором, rollback операции не оставляет событий. Сейчас события нет → BUG-001. Для class_bookings повторить после B. | test_membership_freeze.py, test_membership_refund.py |
| TX-10 High Price (после C) | P1, функция и триггер C установлены | Проверить прямой UPDATE price от fitness_app и от разрешённой роли владельца. При разрешённом прямом UPDATE сверить историю, автора согласно договорённости C, данные до/после. затем rollback. | Роль API 42501, правомерное изменение владельца либо вносит историю в той же транзакции, либо отклоняется защитой выбранного контракта C. Никакого изменения цены без истории. | test_membership_plan_repository.py |
| TX-11 High Refund & Usage | Новый M с O1, booked или D/K | Из §2 создать B-in, D, D+K, отдельно M с исходным платежом другой суммы и M-exp без использования. Запрашивать возврат под A раздельно. | При booked/D/K/несовпадающей сумме → 409 Membership cannot be refunded без изменений. Просто expired без использования допустим, 200 и cancelled. По отсутствию C для этих тестов skip не нужен. | test_membership_refund.py |

## 8. Конкурентный доступ

Подготовьте разные AsyncSession и принудительно получите подключение у каждой. Проверяйте два различных `pg_backend_pid()`. Используйте `asyncio.Barrier` перед INSERT/вызовом SQL либо блокировку строки в одной транзакции и наблюдение `pg_blocking_pids` из третьего соединения. Ограничьте ожидание через timeout. Фиксированный sleep без наблюдаемого пересечения не доказывает гонку. Контролируйте, кто выигрывает, если сценарий требует порядок, и закрывайте все задачи в finally.

| ID, приоритет и тип | Предусловие / функция | Транзакция T1 | Транзакция T2 | Допустимый порядок, результат и состояние БД | Файл |
|---|---|---|---|---|---|
| CC-01 High Concurrency | Новый один и тот же email, register_client | SELECT не видит пользователя. Остановить на барьере перед INSERT. Затем INSERT и commit. | Такой же SELECT и барьер. INSERT после одновременного открытия шлюза. | Победитель произвольный, один успех 201, другой UserAlreadyExistsError/409 Email is already registered. Одна строка users, конфликт именно users_email_key. Доработать уже имеющийся тест, чтобы обе стороны прошли предварительный SELECT. | test_user_integration.py |
| CC-02 High Concurrency | Один C1 без live, P1 активен, после C | Независимая покупка, барьер перед вызовом SQL. | Та же покупка с другого PID. | Один 201, другой ActiveMembershipAlreadyExistsError/409 A live membership already exists. Одна membership, одна succeeded purchase. Повторять после установки функции без ослабления skip. | test_membership_concurrency.py |
| CC-03 High Concurrency | P1, цена/условия различаются, после C | Захватить FOR UPDATE на тарифе и обновить полный набор параметров без commit. | Запустить покупку, наблюдать блокировку, затем отпустить T1. | При T1 первой, 201 со всем новым снимком и совпадающим amount. При покупке первой, весь старый снимок, дальнейшая правка не меняет его. Вариант T1 rollback тоже оставляет старые условия. Без смешивания атрибутов двух версий. | test_membership_concurrency.py |
| CC-04 High Concurrency | Новый M active, freeze на 2 дня | Начать freeze, барьер перед SQL. | То же независимое подключение. | Ровно одна 201, вторая 409 Membership is not active. Одна строка и +48h. Существующий тест уже контролирует PID, добавить точный HTTP/detail при необходимости. | test_membership_lifecycle_concurrency.py |
| CC-05 High Concurrency | M с оплатой, два активных admin | Refund A1, барьер перед SQL. | Refund A2, независимое подключение. | Один 200, другой 409 Membership already refunded. Один refund и сохранённый purchase, cancelled. Проверить возможный порядок обоих акторов и лимит времени. | test_membership_lifecycle_concurrency.py |
| CC-06 High Concurrency | C1 с одним live M с оплатой, новый активный P1, после C | Refund M, общая блокировка владельца. | Purchase для C1. Прогнать с каждым удерживаемым владельцем по очереди. | Если refund первый: 200 + 201, старый cancelled, новый один live, на старом purchase+refund, на новом purchase. Если purchase первая увидела M active: 409 A live membership already exists, после отпуска refund 200, новых покупок нет. Потеря платежа или две live недопустимы. | test_membership_concurrency.py |
| CC-07 High Concurrency | Нет броней, активный M, B-in. Сейчас SQL-фикстура, затем B | Блокирует users → class_sessions → memberships и добавляет booked без commit. | Freeze или refund той же записи. Дождаться ожидания T1. | После COMMIT T1 freeze → 409 A booked class starts during the freeze, refund → 409 Membership cannot be refunded. Без новых freeze/refund, бронь сохранилась. Текущие тесты реализуют этот порядок через fixtures. | test_membership_lifecycle_concurrency.py |
| CC-08 High Concurrency | Реальный B после интеграции, слот внутри либо после freeze | Freeze или refund захватывает владельца первой, commit после ожидания. | Бронирование B обязано дождаться владельца и пересчитать состояние. В других вариантах check-in/no_show/compensation B лочит те же ссылки по общему протоколу. | Новая бронь после freeze запрещена и для занятия после ends_at, а после refund для cancelled. Если B успевает дебет до refund, refund отклоняется даже после credit. Документировать код/тело B по его реальному контракту. | test_membership_lifecycle_concurrency.py, после B — его существующий integration-модуль |
| CC-09 Medium Concurrency | Два процесса sync, сохранённый stale M, общий порядок UUID | Читает кандидата и захватывает владельца, синхронизирует. | Читает того же кандидата до коммита, пытается заблокировать владельца. | Только одна фактическая смена status, второй процесс перепроверяет и пропускает. Состояние и итог числа обновлений совпадают, deadlock не требуется. | test_membership_status.py |
| CC-10 High Concurrency | После C два запроса смены цены P1 с разными admin | Блокирует тариф, меняет значение и коммитит. | Пытается сменить цену того же тарифа. | Две разные записи, new_price первой равна old_price второй, итоговая цена последняя. Автор верен, rollback обоих полей у ошибочной операции. Уже покрыто условным тестом цепочки, усилить наблюдаемой блокировкой. | test_membership_plan_service.py |

Транзакционный retry: проверить unit-мэппинг 40P01/40001, а при воспроизведении на выделенной БД — 503 `Transaction was interrupted, try again` для freeze/refund и отсутствие частичных записей. Ретрая в коде нет. Настоящие B-операции проверяют согласованный порядок `users → class_sessions → memberships → class_bookings → membership_usage`. Внутри таблицы несколько строк блокируются по PK. Не подменять отсутствие реализации B искусственным HTTP endpoint.

## 9. Условные проверки и дефекты

| ID | Приоритет / ответственный | Факт на аудируемом срезе | Что должен зафиксировать C |
|---|---|---|---|
| BUG-001 | High / C с A и B | На чистом Alembic head таблица audit_logs есть, пользовательских триггеров и прикладного писателя нет. | Для простого freeze/refund зафиксировать отсутствие ожидаемого события memberships. После поставки проверить actor, старые и новые данные, запись class_bookings после B, атомарность. |
| BUG-002 | High / A | `POST /api/v1/auth/register` без full_name вернул 422 с `detail[0].input.password`, хотя пароль скрыт из repr и DTO успеха. | Использовать синтетический пароль, приложить ответ с редактированным значением. Ожидание после фикса: 422 с указанием поля ошибки и без пароля во всём ответе. Проверить аналогично create_trainer, логин и тело с неверной длиной пароля. |
| GAP-C01 | High / C и A | purchase_membership(uuid,bigint,text) отсутствует. Маршрут под клиентом возвращает 503 без записи. | Сейчас проверить fallback. После поставки выполнить 11 условных тестов и новые CC-06/TX кейсы, сопоставить возвращаемые UUID и FM101–FM104. |
| GAP-C02 | High / C и A | Функция change_membership_plan_price(bigint,numeric,uuid) и серверный audit цены отсутствуют. | Сейчас проверить rollback PATCH. После поставки выполнить 3 условных теста плюс TX-10, положительный и отрицательный аудит изменения цены. |
| GAP-B01 | High / B с A | Реального бронирования, списаний и компенсаций нет. | SQL-фикстуры допустимы для B-in/B-out/D/K и общего протокола. В сквозном тесте после B проверить вместимость, overlap клиента, резервы, check-in/no-show, 2h отмены, attended FK-контекст, компенсирующую пару и `visits_left == purchased_visit_limit + SUM(delta)`. |
| RISK-001 | Medium / A/B | `membership_effective_status` не применяет starts_at, зато запрос live фильтрует это поле. | Фикстура будущего или неконсистентного абонемента в PG, сопоставить GET detail/live. В отчёте отделить диагностический риск от дефекта только в поддерживаемом сценарии импорта. |

## 10. Организация исходников тестов

- Дополнять существующие `tests/test_*.py` из матрицы. Сценарии с покупкой остаются в `test_membership_api.py`, `test_membership_service.py` и `test_membership_concurrency.py`. Нового дублирующего файла `test_membership_purchase.py` не требуется.
- Использовать `conftest.py` для общих ограничений изоляции и fixtures. Расширять `membership_cases.py` / `lifecycle_cases.py` вместо копирования SQL в каждый файл. Для внутренней API unit-валидации использовать текущий TestClient и overrides с очисткой в finally.
- Отдельный `tests/test_postgres_constraints.py` уместен для TX-08, поскольку `test_models.py` компилирует metadata SQL без живых нарушений. Проверять только отсутствующие реальные случаи, а не дублировать все декларации. При появлении B использовать его тестовые файлы, отдельные имена выбрать по фактической структуре.
- Для модулей с условной SQL-интеграцией оставлять явную проверку наличия функции. Не добавлять заглушку, после которой условный тест выглядит пройденным. Когда функции установлены, ошибки прав или поведения должны приводить к failed, а не skipped.

## 11. Итоговый отчёт C

Укажите ветку/hash, версии Python/Pytest/FastAPI/Pydantic/PostgreSQL, head Alembic и наличие обеих функций C. Отдельно покажите число новых/дополненных тестов, collected, passed, failed, skipped (с причинами), покрытые маршруты, непокрытые сценарии, результаты каждого CC-кейса с двумя PID и наблюдением блокировки. Приложите команды запуска и указание режима owner/API. Список skipped не считать успешной приёмкой отсутствующего блока.

Шаблон дефекта:

| Поле | Что заполнить |
|---|---|
| ID | BUG-XXX |
| Компонент | Точный endpoint/функция и модуль |
| Серьёзность | Critical / High / Medium / Low |
| Шаги | Предусловия, вымышленные IDs, действия и запрос |
| Ожидается | Правило v1 и контракт, код и состояние таблиц |
| Фактически | HTTP, detail, SQLSTATE отдельно, состояние таблиц, выдержка логов без секретов |
| Связанный тест | Файл::имя и воспроизводящая команда |
| Ответственный | A / B / C или совместный контракт |

Приёмка: все 26 реально подключённых операций присутствуют в матрице, проверены применимые позитивные и отрицательные случаи, роли и принадлежность, commit и rollback, конкурентные операции, соблюдена изоляция. Сейчас отсутствующие B/C перечислены как отложенные с критериями возобновления. Существующие корректные тесты сохранены, найденные дефекты задокументированы и переданы ответственным без тихого изменения ожидаемого бизнес-правила.
