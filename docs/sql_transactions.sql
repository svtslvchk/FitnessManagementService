-- Только для изолированной демонстрационной БД.
-- Добавляет нового клиента, абонемент, оплату и возврат.
\set ON_ERROR_STOP on

DO $$
BEGIN
    IF right(current_database(), 5) <> '_demo' THEN
        RAISE EXCEPTION 'Сценарий разрешён только в базе с суффиксом _demo';
    END IF;
END $$;

SELECT id AS admin_id FROM users
WHERE email = 'c-demo-admin@example.com' AND role = 'admin' AND is_active \gset
SELECT id AS plan_id FROM membership_plans WHERE is_active ORDER BY id LIMIT 1 \gset

\echo Покупка: COMMIT
BEGIN;
INSERT INTO users(full_name, email, password_hash, role)
VALUES ('Проверка транзакций', 'transaction-' || gen_random_uuid() || '@example.invalid',
        'disabled-demo-account', 'client')
RETURNING id AS client_id \gset
SET LOCAL ROLE fitness_app;
SELECT * FROM purchase_membership(:'client_id'::uuid, :plan_id, 'card') \gset
COMMIT;
\echo Абонемент: :membership_id

SELECT m.status, count(p.id) FILTER (WHERE p.operation = 'purchase') AS purchases,
       count(p.id) FILTER (WHERE p.operation = 'refund') AS refunds
FROM memberships m LEFT JOIN payments p ON m.id = p.membership_id AND p.status = 'succeeded'
WHERE m.id = :'membership_id'::uuid GROUP BY m.status;

\echo Возврат: внутри транзакции
BEGIN;
SET LOCAL ROLE fitness_app;
SELECT refund_membership(:'admin_id'::uuid, :'membership_id'::uuid);
RESET ROLE;
SELECT m.status, count(p.id) FILTER (WHERE p.operation = 'purchase') AS purchases,
       count(p.id) FILTER (WHERE p.operation = 'refund') AS refunds
FROM memberships m LEFT JOIN payments p ON m.id = p.membership_id AND p.status = 'succeeded'
WHERE m.id = :'membership_id'::uuid GROUP BY m.status;
ROLLBACK;

\echo После ROLLBACK
SELECT m.status, count(p.id) FILTER (WHERE p.operation = 'purchase') AS purchases,
       count(p.id) FILTER (WHERE p.operation = 'refund') AS refunds
FROM memberships m LEFT JOIN payments p ON m.id = p.membership_id AND p.status = 'succeeded'
WHERE m.id = :'membership_id'::uuid GROUP BY m.status;

\echo Повторный возврат: COMMIT
BEGIN;
SET LOCAL ROLE fitness_app;
SELECT refund_membership(:'admin_id'::uuid, :'membership_id'::uuid);
COMMIT;

SELECT m.status, count(p.id) FILTER (WHERE p.operation = 'purchase') AS purchases,
       count(p.id) FILTER (WHERE p.operation = 'refund') AS refunds
FROM memberships m LEFT JOIN payments p ON m.id = p.membership_id AND p.status = 'succeeded'
WHERE m.id = :'membership_id'::uuid GROUP BY m.status;
