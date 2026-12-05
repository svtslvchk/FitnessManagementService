# Этап 5C.0. Исправления A и передача контрактов B/C

Срез от 05.12.2026. Исходная ветка `main` была на `88f42441cd40c26d75854a34e521d2219584aef6` и содержала документы аудита. Код этапов 4 и 5A проверен в ветке `codex/stage-5c0-a-fixes`, созданной от `feature/membership-lifecycle` на `52306e66b797ed85674c345c4b498250393dd8ed`. Исправления оставлены в рабочем дереве. Оригинальные контракты и ТЗ для C доступны как `main:docs/api/backend_contracts.md` и `main:docs/tasks/stage_5c_0_testing.md`.

В ручном отчёте C указаны 99 PASS, 1 FAIL, 18 BLOCKED и 3 UI ONLY по 121 сгруппированной строке. Фактический hash и Alembic head того прогона не установлены. Ни эти числа, ни прежний прогон pytest не относятся к повторному запуску ниже.

## Воспроизведение и результат

| Пункт | Результат |
|---|---|
| BUG-002 | В исходном срезе регистрация без `full_name` возвращала тестовый пароль в `detail[].input.password`. Неизвестный JSON-ключ мог попасть в `loc`. Общий обработчик RequestValidationError теперь возвращает только `type`, `loc`, `msg`. Сообщения статические, неизвестный ключ заменяется на `<extra>`. Обработчик не читает и не логирует тело. Для ошибки внутренней LoginSchema сохранён строковый `422 Invalid login form`. |
| RISK-001 | На ревизии `a18f361dac92` будущий сохранённый `active` с нулевым остатком вычислялся как `exhausted` до начала срока. Синхронизация могла записать это значение и освободить слот частичного UNIQUE. Миграция `2c734910fa62` сохраняет статус до `starts_at` и добавляет SQL-предикаты срока и доступности. Тест проверил сохранение резерва после CLI и SQLSTATE 23505 индекса `ux_memberships_one_live_per_user` для второго live. |
| GAP-C01 | Функции покупки нет в PostgreSQL. API сохраняет `503 Membership purchase mechanism is unavailable` без записей. Требуется миграция C. |
| GAP-C02 | Функции смены цены нет. API сохраняет `503 Price history mechanism is unavailable` при другой цене и откатывает остальные поля PATCH. Требуется миграция C. |
| BUG-001 | В каталоге нет пользовательских триггеров на memberships и class_bookings. Фактическая успешная заморозка в выделенной БД дала новый статус `frozen` и ноль событий для этого абонемента в audit_logs. Требуются триггеры C. |
| UI ONLY | Невалидный `membership_id`, `limit=0` в истории заморозок и невалидный `payment_id` проверены прямыми HTTP-запросами в TestClient. Все возвращают backend `422` с правильным `loc`. |

## Доступность для B и резерв для C

- `public.membership_effective_status(item public.memberships, as_of timestamptz)` определяет статус. До `starts_at` сохраняет имеющийся статус. С начала действия правила те же: `cancelled` терминален, затем проверка истечения, действующая заморозка, расход посещений и `active`. Нового статуса нет.
- `public.membership_is_in_period(item public.memberships, as_of timestamptz)` проверяет `starts_at <= as_of < expires_at`. Чтение текущего абонемента использует этот предикат, дополнительно включает `frozen` в понятие действующего. GET по UUID до начала может вернуть запись со статусом `active`, GET `/me/active` её не выдаёт. GET не меняет БД.
- `public.membership_is_usable_at(item public.memberships, as_of timestamptz)` требует период, сохранённый live и вычисленный `active`. В Python есть `MembershipRepository.is_usable_at(membership_id, *, as_of)`. У отсутствующей записи результат Python `False`.
- Для бронирования B под общими блокировками отдельно проверяет доступность на момент операции и попадание `session.starts_at` в период. Будущее занятие за пределами заморозки не разрешает оформить бронь во время заморозки. Право владельца, остаток с резервами и вместимость проверяются по правилам B.
- Purchase C должен искать **сохранённую** строку `active/frozen` под блокировкой, даже если она ещё не началась или фактически истекла. Пересчитать через `membership_effective_status` под теми же блокировками. Будущий live сохраняет свой резерв. Предикат доступности для бронирования не подходит для проверки второй покупки. Freeze уже проверяет начало периода и фактический `active` внутри SQL. Refund по бизнес-правилу не требует действующего периода.

## Контракты для миграций C

### Покупка

Вызов в [репозитории](../../app/repositories/membership_repository.py) ожидает `public.purchase_membership(uuid, bigint, text)` и ровно одну строку `membership_id uuid, payment_id uuid`. Вызов позиционный: UUID клиента, тариф, `cash` или `card`. Актор извлекается из JWT. C перепроверяет роль и активность, берёт `users FOR UPDATE → memberships FOR UPDATE`, читает одну версию тарифа под `FOR SHARE` или строже. Длительность считается периодами по 24 часа. Снимок, инициализация `visits_left`, успешный purchase и ответ функции входят в транзакцию Unit of Work.

| SQLSTATE | Обработка A |
|---|---|
| FM101 | Некорректный актор → 403 `Only active clients can purchase` |
| FM102 | Тариф отсутствует → 404 `Membership plan not found` |
| FM103 | Тариф неактивен → 409 `Membership plan is inactive` |
| FM104 | Есть действующий абонемент → 409 `A live membership already exists` |
| 23505, `ux_memberships_one_live_per_user` | Тот же конфликт 409. Иные индексы и ошибки сохраняют своё значение. |

EXECUTE для `fitness_app`, доступ PUBLIC отозван, прямые изменения memberships/payments роли приложения запрещены. Если используется SECURITY DEFINER, нужен безопасный search_path и квалифицированные имена. Не завершать транзакцию внутри функции. После установки запустить условные тесты cash/card, expired/frozen/exhausted, rollback платежа, параллельной покупки и конкурентного изменения тарифа.

### Цены

[Репозиторий](../../app/repositories/membership_plan_repository.py) проверяет `public.change_membership_plan_price(bigint, numeric, uuid)`, вызывает её через SELECT и перечитывает атрибут `price`. Скаляр результата клиент Python не использует. Аргументы: ID тарифа, новая Decimal цена, UUID администратора. Сервис уже держит row lock тарифа. Если C потребуется также блокировать строку администратора, с A нужно согласовать порядок прежде, чем добавлять users lock после тарифа.

Ожидается проверка полномочий, допустимой цены, ровно одна запись old/new/actor при изменении и ноль при неизменной цене. Прямой UPDATE не должен обходить запись истории. Для PATCH цены вся транзакция, включая прочие поля, должна откатываться при ошибке. Проверить EXECUTE, запрет UPDATE price роли API, неизменность купленного снимка и последовательность конкурентных изменений.

### Аудит

Использовать существующую `public.audit_logs` и триггеры на `memberships`, `class_bookings`. Устанавливать UUID проверенного инициатора внутри транзакции. Предлагаемый для согласования способ — `set_config('fitness.actor_id', actor_id::text, true)`, где третий аргумент ограничивает значение транзакцией. Отдельно проверить переиспользование соединения после commit и rollback. В служебном вызове без актёра `changed_by=NULL`. Ограничить полномочия SQL-роли и запретить произвольную запись в журнал. Триггер фиксирует old/new, timestamp и table_name/record_id/operation в предметной транзакции. Триггер на бронь можно проверять SQL-фикстурой до API B.

## Повторный запуск в изолированной среде

Проверенный Alembic head `2c734910fa62`. Выполнен цикл upgrade → downgrade до `a18f361dac92` → upgrade. Среда: Python 3.12.15, PostgreSQL 17.12, FastAPI 0.165.0, Starlette 1.10.0, Pydantic 2.14.4, SQLAlchemy 2.0.58, asyncpg 0.32.0, Alembic 1.20.1, PyJWT 2.15.1, pytest 9.2.0, pytest-asyncio 1.5.0, httpx 0.29.0.

- **136 собрано, 122 passed, 0 failed, 14 skipped** с PostgreSQL. Из пропусков 11 ждут функцию покупки, 3 — механизм истории цен.
- **67 passed, 69 skipped** без PostgreSQL. Проверки валидации прошли и без БД.
- Независимую ручную повторную приёмку всех маршрутов выполняет C после установки серверных механизмов. Сквозные booking/check-in/compensation остаются за B.

```bash
audit_compose() {
  printf 'services:\n  test_db:\n    ports: !reset []\n' |
    docker compose -p fitness-5c0-a-fixes --env-file .env.test -f compose.test.yaml -f - "$@"
}
audit_compose run --build --rm test_runner alembic upgrade head
audit_compose run --rm test_runner alembic current
audit_compose run --rm test_runner python -m pytest -q -rs -p no:cacheprovider
```

## Ручная проверка в Swagger

На локальном стенде для проверки примените `venv/bin/alembic upgrade head` и запустите API через `docker compose up --build -d`. Не подключайте фикстуры к рабочей базе.

1. В `POST /api/v1/auth/register` отправьте неполный объект:

```json
{"email":"missing-name-5c0@example.com","password":"ExampleTestPassword123!"}
```

Ожидаемый `422` без создания пользователя:

```json
{"detail":[{"type":"missing","loc":["body","full_name"],"msg":"Field required"}]}
```

2. Проверьте успешную регистрацию клиента через тот же endpoint:

```json
{"full_name":"Swagger Lifecycle Risk","email":"swagger-lifecycle-risk@example.com","password":"ExampleTestPassword123!"}
```

Ожидается `201`. В **Authorize** используйте email в `username` и пароль в `password`. Для ошибочного login задайте `grant_type=wrong` в форме `POST /api/v1/auth/login`, ожидайте `422` со списком безопасных ошибок. При `username=broken` и корректной по форме заявке ожидается прежнее строковое сообщение `Invalid login form`.

3. Для создания тренера переключите **Authorize** на администратора. В `POST /api/v1/users/trainers` отправьте тело из первого шага с email `trainer-missing-5c0@example.com`. Ожидается тот же `422`. Затем отправьте корректное тело и проверьте `201` с ролью trainer:

```json
{"full_name":"Swagger Trainer 5C0","email":"trainer-5c0@example.com","password":"ExampleTestPassword123!"}
```

4. Для проверки будущего абонемента без функции C сначала создайте тариф через `POST /api/v1/membership-plans` под admin и сохраните числовой id.

```json
{"name":"Swagger 5C0 Status","duration_days":30,"visit_limit":12,"freeze_days_limit":7,"price":"4099.25"}
```

Подготовьте абонемент для `swagger-lifecycle-risk@example.com` [демо-фикстурой](../../tests/fixtures/lifecycle_swagger_seed.sql) в отдельной dev БД. Для проверки RISK-001 в той же независимой базе установите этой единственной fixture-строке `starts_at` на один день в будущем, `expires_at` через 30 дней после него, `visits_left=0` и `status='active'`. Это искусственный случай для проверки защиты, поэтому без SQL-подготовки его в Swagger создать нельзя.

Войдите под клиентом из пункта 2. `GET /api/v1/memberships/{membership_id}` вернёт `200` и `"status":"active"`. `GET /api/v1/memberships/me/active` вернёт `404 No live membership`. `POST /api/v1/memberships/{membership_id}/freeze` с `{"days_count":1}` вернёт `409 Membership is not active`. После `venv/bin/python -m app.commands.sync_membership_statuses` будущая запись должна оставить сохранённый `active`. Точные пограничные времена включены в интеграционные тесты.

5. Три UI ONLY проверяются прямыми HTTP-запросами с JWT администратора. Подставьте значение токена из тестового входа в переменную `TEST_JWT`.

```bash
curl -i -H "Authorization: Bearer $TEST_JWT" http://localhost:8000/api/v1/memberships/bad
curl -i -H "Authorization: Bearer $TEST_JWT" 'http://localhost:8000/api/v1/memberships/00000000-0000-4000-8000-000000000001/freezes?limit=0'
curl -i -H "Authorization: Bearer $TEST_JWT" http://localhost:8000/api/v1/payments/bad
```

Все три ответа — `422`. Локации, соответственно, `["path","membership_id"]`, `["query","limit"]` и `["path","payment_id"]`.
