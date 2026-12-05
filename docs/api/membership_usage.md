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
| `compensate_visit(usage_id: UUID, actor_id: UUID)` | Запись `MembershipUsageReadSchema` с `delta=1`, `reason=admin_correction` и ссылкой `compensates_usage_id` на исходный дебет. Актор должен быть активным администратором. |

`MembershipUsageRepository` предоставляет `get_by_id`, `get_by_id_for_update`, `get_debit_by_booking_id`, `get_compensation_by_debit_id`, `get_by_membership_id`, `create_debit`, `create_compensation` и `count_booked`. Для подсчёта переиспользуется `public.count_membership_bookings(uuid)`. Методы создания записей — низкоуровневые. Вызывайте операции сервиса, если требуется изменить журнал и остаток вместе.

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
| `VisitCompensationNotAllowedError` | Источник не дебет, ссылки поменялись либо возврат превысит купленный лимит. |
| `VisitAlreadyCompensatedError` | Для дебета уже есть компенсация. |
| `MembershipReactivationConflictError` | PostgreSQL отклонил реактивацию по индексу `ux_memberships_one_live_per_user`. Нужен rollback. |
| `MembershipUsageConflictError` | Связанная строка исчезла или ссылки изменились между чтением и захватом блокировок. |

## PostgreSQL и права

Структура Alembic уже содержит составной FK журнал → бронь с абонементом, CHECK направления и причины, частичный UNIQUE одного дебета на бронь и уникальную ссылку компенсации. Изменения модели и миграций не нужны. В текущем срезе нет функций PostgreSQL C для записи дебета или компенсации. Существующие SQL-функции отвечают за подсчёт резерва и пересчёт статуса. Если C добавит операции записи, интеграция должна использовать одного исполнителя для пары «журнал + остаток».

Транзакционные методы записи требуют разрешённой сессии. Текущая роль API `fitness_app` не может прямо писать журнал и обновлять абонемент. Полное чтение журнала зависит от SELECT на таблицу, который штатный мигратор выдаёт через default privileges. В базе с другим владельцем таблиц у `fitness_app` могут быть права только на колонки `membership_id` и `delta`. Для HTTP-интеграции с B нужны совместно согласованные функции и права, без расширения полномочий API до владельца БД.

## Проверка

Методы вызываются внутри backend, поэтому в Swagger для них нет запросов. Из корня проекта в WSL запустите проверки на отдельной PostgreSQL. Для каждого сценария тесты сами создают клиента, администратора, тариф, абонемент, занятие и бронь. Для check-in тест также создаёт `Visit`.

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

Ожидается `14 passed`. Сценарии проверяют следующие результаты.

1. При остатке 12, одной брони `booked` и одной `no_show` доступно 11. Бронь другого абонемента в резерв не попадает. Две брони при остатке 1 вызывают ошибку целостности.
2. При остатке 1 и одной брони `booked` доступно 0. Check-in создаёт `Visit` и `check_in` с `delta=-1`, остаток становится 0, статус `exhausted`. После отката бронь снова `booked`, остаток 1, посещения и записи журнала нет.
3. При остатке 1 и одной брони `booked` списание за другую бронь `no_show` отклоняется. После снятия резерва остаток становится 0, статус `exhausted`. Компенсация от активного администратора возвращает 1 и статус `active`, в истории сохраняются обе записи. Клиенту и повторной компенсации сервис отказывает.
4. Если у клиента уже есть другой действующий абонемент, компенсация, которая восстановила бы прежний, завершается конфликтом. Остаток и журнал после отката сохраняют исходные значения.
5. Два параллельных вызова для одной брони получают один UUID списания и уменьшают остаток ровно один раз.
6. После истечения абонемента можно обработать no-show за занятие из действовавшего периода. Статус остаётся `expired`. Повтор возвращает исходную запись, смена результата на `attended` вызывает конфликт.
7. Отдельно проверяются занятие до начала либо ровно в момент окончания абонемента, заморозка, отмена абонемента или занятия и ранние check-in/no-show.

Пример результата `get_balance` при одном резерве.

```json
{"visits_left":12,"reserved_visits":1,"available_visits":11}
```
