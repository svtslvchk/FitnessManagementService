-- Только для владельца отдельной БД PostgreSQL. Синтетические данные; запуск через psql -v ON_ERROR_STOP=1.
BEGIN;
SET LOCAL TIME ZONE 'UTC';
DO $guard$
BEGIN
    IF right(current_database(), 5) <> '_demo' THEN
        RAISE EXCEPTION 'Analytics demo seed requires a dedicated database ending in _demo';
    END IF;
END;
$guard$;
SELECT pg_advisory_xact_lock(506701, 1);

INSERT INTO public.users (id, full_name, email, password_hash, role, is_active, created_at)
VALUES (md5('fitness-c-demo:admin')::uuid, 'Demo Analytics Admin', 'c-demo-admin@example.com',
        '$argon2id$v=19$m=65536,t=3,p=4$Xh0NWgmpCRcJVoHlLBbDrw$q9PwqSqV++fjs5k3Ajg2nn0WfzXiGfw+lDp4CVlyh3U', 'admin', true, date_trunc('day', now()) - interval '180 days')
ON CONFLICT (id) DO NOTHING;

CREATE TEMP TABLE c_demo_anchor ON COMMIT DROP AS
SELECT created_at + interval '180 days' AS ts FROM public.users
WHERE id = md5('fitness-c-demo:admin')::uuid AND email = 'c-demo-admin@example.com' AND role = 'admin';
DO $guard$
BEGIN
    IF (SELECT count(*) FROM c_demo_anchor) <> 1 THEN
        RAISE EXCEPTION 'Demo admin namespace conflict';
    END IF;
END;
$guard$;

INSERT INTO public.users (id, full_name, email, password_hash, role, is_active, created_at)
SELECT md5('fitness-c-demo:client:' || n)::uuid, 'Demo Analytics Client ' || n,
       'c-demo-client-' || n || '@example.com', '$argon2id$v=19$m=65536,t=3,p=4$Xh0NWgmpCRcJVoHlLBbDrw$q9PwqSqV++fjs5k3Ajg2nn0WfzXiGfw+lDp4CVlyh3U', 'client', n <> 7,
       ts - (170 - n * 2) * interval '24 hours'
FROM c_demo_anchor CROSS JOIN generate_series(1, 10) AS g(n)
WHERE true
ON CONFLICT (id) DO NOTHING;
INSERT INTO public.users (id, full_name, email, password_hash, role, is_active, created_at)
SELECT md5('fitness-c-demo:trainer')::uuid, 'Demo Analytics Trainer', 'c-demo-trainer@example.com',
       '$argon2id$v=19$m=65536,t=3,p=4$Xh0NWgmpCRcJVoHlLBbDrw$q9PwqSqV++fjs5k3Ajg2nn0WfzXiGfw+lDp4CVlyh3U', 'trainer', true, ts - interval '160 days' FROM c_demo_anchor
WHERE true
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.membership_plans (name, description, duration_days, visit_limit, freeze_days_limit, price)
VALUES ('C Demo Standard', 'Synthetic analytics stage 1', 30, 12, 7, 3000),
       ('C Demo Premium', 'Synthetic analytics stage 1', 30, 20, 7, 5000)
ON CONFLICT (name) DO NOTHING;
DO $guard$
BEGIN
    IF (SELECT count(*) FROM public.membership_plans WHERE name IN ('C Demo Standard', 'C Demo Premium')
        AND description = 'Synthetic analytics stage 1') <> 2 THEN
        RAISE EXCEPTION 'Demo plan namespace conflict';
    END IF;
END;
$guard$;

-- Исторические контрольные данные добавляются напрямую; начальные и итоговые цены согласованы с историей.
INSERT INTO public.plan_price_history (plan_id, old_price, new_price, changed_by, changed_at)
SELECT p.id, h.old_price, h.new_price, md5('fitness-c-demo:admin')::uuid,
       a.ts - h.days_ago * interval '24 hours'
FROM (VALUES ('C Demo Standard', 2500, 2800, 120), ('C Demo Standard', 2800, 3000, 60),
             ('C Demo Premium', 4500, 5000, 100)) AS h(name, old_price, new_price, days_ago)
JOIN public.membership_plans p ON p.name = h.name CROSS JOIN c_demo_anchor a
WHERE NOT EXISTS (SELECT 1 FROM public.plan_price_history x
    WHERE x.plan_id = p.id AND x.changed_at = a.ts - h.days_ago * interval '24 hours'
      AND x.old_price = h.old_price AND x.new_price = h.new_price);

CREATE TEMP TABLE c_demo_memberships ON COMMIT DROP AS
SELECT md5('fitness-c-demo:membership:' || key)::uuid AS id,
       md5('fitness-c-demo:client:' || client_no)::uuid AS user_id,
       p.id AS plan_id, p.duration_days, p.visit_limit, p.freeze_days_limit,
       CASE WHEN plan_name = 'C Demo Standard' THEN
           CASE WHEN days_ago > 120 THEN 2500 WHEN days_ago > 60 THEN 2800 ELSE 3000 END
           ELSE CASE WHEN days_ago > 100 THEN 4500 ELSE 5000 END END::numeric AS purchased_price,
       a.ts - days_ago * interval '24 hours' AS starts_at,
       a.ts - days_ago * interval '24 hours' + (p.duration_days + CASE WHEN s.status = 'frozen' THEN 3 ELSE 0 END) * interval '24 hours' AS expires_at,
       s.status, key
FROM (VALUES
    ('1-old', 1, 'C Demo Standard', 155, 'expired'),
    ('1-mid', 1, 'C Demo Standard', 90, 'expired'),
    ('1-new', 1, 'C Demo Premium', 9, 'active'),
    ('2-refund', 2, 'C Demo Premium', 65, 'cancelled'),
    ('3-freeze', 3, 'C Demo Standard', 10, 'frozen'),
    ('4-expiring', 4, 'C Demo Standard', 27, 'active'),
    ('5-old', 5, 'C Demo Premium', 135, 'expired'),
    ('6-live', 6, 'C Demo Premium', 20, 'active'),
    ('7-old', 7, 'C Demo Standard', 80, 'expired'),
    ('8-old', 8, 'C Demo Standard', 140, 'expired'),
    ('8-new', 8, 'C Demo Standard', 45, 'expired'),
    ('10-live', 10, 'C Demo Standard', 2, 'active')
) AS s(key, client_no, plan_name, days_ago, status)
JOIN public.membership_plans p ON p.name = s.plan_name CROSS JOIN c_demo_anchor a;

INSERT INTO public.memberships (id, user_id, plan_id, purchased_price, purchased_duration_days,
    purchased_visit_limit, purchased_freeze_days_limit, visits_left, starts_at, expires_at, status, created_at)
SELECT id, user_id, plan_id, purchased_price, duration_days, visit_limit, freeze_days_limit,
       visit_limit, starts_at, expires_at, status, starts_at FROM c_demo_memberships
WHERE true
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.membership_freezes (id, membership_id, starts_at, ends_at, days_count, created_at)
SELECT md5('fitness-c-demo:freeze:3')::uuid, m.id, a.ts - interval '1 day', a.ts + interval '2 days', 3,
       a.ts - interval '1 day'
FROM c_demo_memberships m CROSS JOIN c_demo_anchor a WHERE m.key = '3-freeze'
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.payments (id, membership_id, operation, amount, method, status, created_at)
SELECT md5('fitness-c-demo:payment:' || key)::uuid, id, 'purchase', purchased_price,
       CASE WHEN key = '6-live' THEN 'cash' ELSE 'card' END, 'succeeded', starts_at
FROM c_demo_memberships WHERE true ON CONFLICT (id) DO NOTHING;
INSERT INTO public.payments (id, membership_id, operation, amount, method, status, created_at)
SELECT md5('fitness-c-demo:refund:2')::uuid, id, 'refund', purchased_price, 'card', 'succeeded', starts_at + interval '1 day'
FROM c_demo_memberships WHERE key = '2-refund' ON CONFLICT (id) DO NOTHING;
INSERT INTO public.payments (id, membership_id, operation, amount, method, status, created_at)
SELECT md5('fitness-c-demo:failed:6')::uuid, id, 'purchase', purchased_price, 'card', 'failed', starts_at - interval '1 minute'
FROM c_demo_memberships WHERE key = '6-live' ON CONFLICT (id) DO NOTHING;

SELECT public.c_refresh_analytics_snapshot(md5('fitness-c-demo:admin')::uuid) AS refreshed_at;
SELECT count(*) AS seeded_memberships FROM c_demo_memberships;
COMMIT;
