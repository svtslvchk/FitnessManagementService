# Учёт посещений. Контракт для разработчика B

Используются таблицы `memberships`, `class_bookings`, `membership_usage` и `visits`. Основа — [правила v1](../database/fitness_rules_v1_audited.md) и [контракты backend](backend_contracts.md).

## Подключение

`MembershipUsageService(uow: UnitOfWork)` принимает уже открытый Unit of Work. Репозиторий `uow.membership_usage` использует ту же AsyncSession, что и `uow.users` и `uow.memberships`. Сервис делает flush внутри операции. Решение о commit или rollback принадлежит вызвавшей стороне. Если операция не завершилась успешно, B откатывает всю транзакцию бронирования вместе с изменениями посещения, журнала и остатка.

| Метод сервиса | Результат |
|---|---|
| `get_balance(membership_id: UUID)` | `MembershipVisitBalanceSchema`. `visits_left`, `reserved_visits` и `available_visits = visits_left - reserved_visits`. Первые два поля читаются в одном SQL-запросе. В резерв входят только `booked` этого абонемента. Отрицательная разница вызывает `MembershipVisitBalanceIntegrityError`. |
| `get_available_visits(membership_id: UUID)` | `int` из того же расчёта. Для новой брони B перепроверяет `> 0` под общей блокировкой. Отдельно проверяет срок, статус и вместимость. |
| `get_usage_history(membership_id: UUID, *, limit: int = 20, offset: int = 0)` | `list[MembershipUsageReadSchema]` от новых записей к старым по `created_at DESC, id DESC`. Limit 1..100, offset 0..2147483647. Для существующего абонемента без операций пустой список. |
| `write_off_visit(booking_id: UUID)` | Запись `MembershipUsageReadSchema` с `delta=-1`. Для `attended` требуется `Visit` и пишется `check_in`. Для `no_show` пишется `no_show`. Повтор той же операции возвращает исходное списание. |
| `compensate_visit(usage_id: UUID, actor_id: UUID)` | Запись `MembershipUsageReadSchema` с `delta=1`, `reason=admin_correction` и ссылкой `compensates_usage_id` на исходный дебет. Актор должен быть активным администратором. Повтор возвращает ту же запись, в том числе при конкурентных вызовах. |

`MembershipUsageRepository` читает записи журнала, создаёт дебет для списания и вызывает `public.compensate_membership_visit(uuid, uuid)` для компенсации. Для резерва переиспользуется `public.count_membership_bookings(uuid)`.

## Списание и компенсация в B

1. B проверяет права и берёт строки в общем порядке `users → class_sessions → memberships → class_bookings → membership_usage`. Внутри таблицы несколько строк блокируются по PK. Затем B переводит бронь в `attended` или `no_show` и при check-in создаёт `Visit`.
2. В той же сессии B вызывает `await uow.session.flush()` после записи результата брони и посещения. Сессия настроена с `autoflush=False`, поэтому статус и `Visit` должны быть записаны до вызова списания.
3. B вызывает `await MembershipUsageService(uow).write_off_visit(booking_id)`. Сервис перепроверяет ссылки под теми же блокировками. Для первого списания занятие должно начинаться в `[starts_at, expires_at)` абонемента и вне его заморозки. Check-in требует `Visit` со временем от 15 минут до начала до конца занятия включительно. No-show допускается после окончания занятия. За отменённое клубом занятие списание недопустимо.
4. Когда B завершает бронь, она выходит из резерва. Даже при `available_visits=0` до её завершения последнее зарезервированное посещение можно списать. Сервис требует `visits_left > 0` и `visits_left - 1 >= COUNT(booked)` после освобождения этого резерва. `MembershipRepository.synchronize_status` пересчитывает состояние на время списания. Если на эту дату приоритет имеет `expired` или `frozen`, статус `exhausted` не выставляется.
5. Для исправления ошибки B передаёт UUID именно исходного дебета и UUID администратора. Компенсация ссылается на тот же абонемент и бронь, сохраняет исходную запись и прибавляет посещение. Если два live-абонемента нарушили бы уникальное ограничение, транзакция должна откатиться целиком. Запись `Visit` и статус брони при компенсации сохраняются.

## Ошибки

| Исключение | Условие |
|---|---|
| `MembershipNotFoundError` | Абонемента нет. |
| `MembershipUsageBookingNotFoundError` / `MembershipUsageNotFoundError` | Нет брони или записи журнала. |
| `MembershipAccessDeniedError` | Актор компенсации не активный администратор. |
| `MembershipVisitBalanceIntegrityError` | Резервы превышают сохранённый остаток. Ошибка содержит UUID абонемента и оба значения. |
| `VisitWriteOffNotAllowedError` | Исход брони расходится с `Visit` или предыдущим списанием, нарушено время check-in/no-show, занятие отменено либо абонемент не покрывает дату занятия. |
| `InsufficientVisitsError` | Посещения закончились или после списания их не хватит для оставшегося резерва. |
| `VisitCompensationNotAllowedError` | Исходная операция имеет `delta=1`. |
| `MembershipVisitCreditNotAllowedError` | Абонемент аннулирован или компенсация превысила бы купленный лимит. |
| `MembershipUsageIntegrityError` | В БД расходятся ссылки дебета и брони, ссылки компенсации либо резерв и остаток. |
| `MembershipReactivationConflictError` | PostgreSQL отклонил реактивацию по индексу `ux_memberships_one_live_per_user`. Нужен rollback. |
| `MembershipUsageConflictError` | Связанная строка исчезла или ссылки изменились между чтением и захватом блокировок. |

## PostgreSQL и права

Миграция `71bbc42c390f` устанавливает функцию компенсации с правом `EXECUTE` для `fitness_app` и даёт SELECT на поля истории. Журнал, остаток, статус и `audit_logs.changed_by` обновляются в одной транзакции. Возврат денег по использованному абонементу по-прежнему запрещён, поскольку исходный дебет остаётся в журнале. `expires_at`, бронь, `Visit` и платежи не меняются. Для просроченного абонемента можно восстановить остаток, статус остаётся `expired`. Аннулированный абонемент отклоняется.

Роль API `fitness_app` использует функцию компенсации без прямых прав на запись журнала и остатка. Для будущего HTTP-списания в B по-прежнему нужна отдельная согласованная операция записи.

## Проверка в Swagger

1. Примените `alembic upgrade head` к локальной базе проекта под владельцем таблиц, как описано в [README](../../README.md#локальный-запуск). Используйте существующего администратора. Зарегистрируйте двух новых клиентов через `POST /api/v1/auth/register`.

```json
{"full_name":"Swagger Usage Owner","email":"swagger-usage-owner@example.com","password":"SwaggerUsageOwner2!"}
```

```json
{"full_name":"Swagger Usage Other","email":"swagger-usage-other@example.com","password":"SwaggerUsageOther2!"}
```

2. Пока B не предоставляет создание брони и фиксацию неявки, подготовьте данные из корня проекта в WSL. Скрипт создаёт тестовый тариф, тренера со специализацией, зал, завершённое занятие, оплаченный абонемент со статусом `exhausted`, бронь `no_show` и дебет `-1`. Он срабатывает только для нового клиента с email `swagger-usage-…@example.com`. Скопируйте `membership_id` и `debit_id` из результата.

```bash
docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v client_email="$1"' sh swagger-usage-owner@example.com < tests/fixtures/membership_usage_swagger_seed.sql
```

3. В Swagger нажмите **Authorize**, введите email владельца в `username` и его пароль. `GET /api/v1/memberships/{membership_id}/balance` должен вернуть `200` и `{"visits_left":0,"reserved_visits":0,"available_visits":0}`. `GET /api/v1/memberships/{membership_id}/usage?limit=1&offset=0` возвращает исходный дебет с `reason=no_show`, `total=1`. Оба GET принимают UUID в пути и не требуют JSON. С токеном второго клиента оба запроса возвращают `403`. С токеном владельца `POST /api/v1/membership-usage/{debit_id}/compensate` тоже возвращает `403`.
4. Авторизуйтесь как администратор. Вызовите `POST /api/v1/membership-usage/{debit_id}/compensate` с телом ниже. Ожидается `200`, `delta=1`, `reason=admin_correction`, `compensates_usage_id` равен `debit_id`.

```json
{}
```

5. Повторите POST с тем же `debit_id` и `{}`. Сервер возвращает `200` с прежним `id` компенсации. Баланс теперь `{"visits_left":1,"reserved_visits":0,"available_visits":1}`. `GET /api/v1/memberships/{membership_id}` показывает `active` с прежним сроком окончания. В истории `total=2`. При `limit=1` и `offset=0` возвращается компенсация, при `offset=1` — исходный дебет.
6. Подставьте в POST `id` самой компенсации вместо `debit_id`. Ожидается `409`. `POST /api/v1/memberships/{membership_id}/refund` с `{}` также возвращает `409`, потому что исходное списание сохраняется.

## Автоматические проверки

Из корня проекта в WSL запустите сценарии на отдельной PostgreSQL. Тесты создают свои сущности и вызывают эти же маршруты с JWT.

```bash
usage_compose() {
  docker compose -p fitness-usage-check --env-file .env.test -f compose.test.yaml -f - "$@" <<'YAML'
services:
  test_db:
    ports: !reset []
YAML
}
usage_compose run --build --rm test_runner alembic upgrade head
usage_compose run --rm test_runner python -m pytest -v -p no:cacheprovider tests/test_membership_usage.py
usage_compose stop test_db
```

Ожидается `17 passed`. Сценарии проверяют следующие результаты.

1. При остатке 12, одной брони `booked` и одной `no_show` доступно 11. Бронь другого абонемента в резерв не попадает. Две брони при остатке 1 вызывают ошибку целостности.
2. При остатке 1 и одной брони `booked` доступно 0. Check-in создаёт `Visit` и `check_in` с `delta=-1`, остаток становится 0, статус `exhausted`. После отката бронь снова `booked`, остаток 1, посещения и записи журнала нет.
3. При остатке 1 и одной брони `booked` списание за другую бронь `no_show` отклоняется. После снятия резерва остаток становится 0, статус `exhausted`. Компенсация от активного администратора возвращает 1 и статус `active`, в истории сохраняются обе записи. Клиенту сервис отказывает, повтор от администратора получает ту же компенсацию.
4. Если у клиента уже есть другой действующий абонемент, компенсация, которая восстановила бы прежний, завершается конфликтом. Остаток и журнал после отката сохраняют исходные значения.
5. Два параллельных вызова для одной брони получают один UUID списания и уменьшают остаток ровно один раз.
6. После истечения абонемента можно обработать no-show за занятие из действовавшего периода. Статус остаётся `expired`. Повтор возвращает исходную запись, смена результата на `attended` вызывает конфликт.
7. Отдельно проверяются занятие до начала либо ровно в момент окончания абонемента, заморозка, отмена абонемента или занятия и ранние check-in/no-show.
8. HTTP-проверки охватывают роли, пагинацию, повторный запрос, запись инициатора, сохранение платежа и запрет денежного возврата после компенсации.

Пример результата `get_balance` при одном резерве.

```json
{"visits_left":12,"reserved_visits":1,"available_visits":11}
```
