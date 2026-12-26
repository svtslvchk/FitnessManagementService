-- Одноразовая загрузка синтетических данных в пустую fitness_perf_demo.
-- По умолчанию 12 000 клиентов (108 062 записи в семи таблицах).
-- Для меньших наборов: -v benchmark_clients=10000 или -v benchmark_clients=11000.
-- Пароли-заглушки не предназначены для авторизации.
\set ON_ERROR_STOP on
\if :{?benchmark_clients}
\else
\set benchmark_clients 12000
\endif
BEGIN;
SELECT set_config('fitness.benchmark_clients', :'benchmark_clients', true);
SET LOCAL TIME ZONE 'UTC';
SELECT pg_advisory_xact_lock(866031);
DO $guard$
BEGIN
    IF current_setting('fitness.benchmark_clients')::integer NOT IN (10000, 11000, 12000) THEN
        RAISE EXCEPTION 'Допустимы 10000, 11000 или 12000 клиентов';
    END IF;
    IF current_database()<>'fitness_perf_demo' THEN RAISE EXCEPTION 'Use fitness_perf_demo only'; END IF;
    IF EXISTS (SELECT 1 FROM public.users) OR EXISTS (SELECT 1 FROM public.membership_plans)
        OR EXISTS (SELECT 1 FROM public.rooms) OR EXISTS (SELECT 1 FROM public.class_types) THEN
        RAISE EXCEPTION 'Benchmark requires an empty, migrated database';
    END IF;
END $guard$;
INSERT INTO public.users(id,full_name,email,password_hash,role,is_active,created_at)
SELECT md5('perf-client:'||n)::uuid,'Synthetic client '||n,'perf-'||n||'@example.invalid','disabled-benchmark-account','client',true,
       timestamptz '2025-07-01 00:00+00' + (n%180)*interval '1 minute'
FROM generate_series(1,:benchmark_clients) n;
INSERT INTO public.users(id,full_name,email,password_hash,role,is_active,created_at)
VALUES (md5('perf-trainer')::uuid,'Synthetic trainer','perf-trainer@example.invalid','disabled-benchmark-account','trainer',true,'2025-07-01 00:00+00'),
       (md5('perf-admin')::uuid,'Synthetic admin','perf-admin@example.invalid','disabled-benchmark-account','admin',true,'2025-07-01 00:00+00');
INSERT INTO public.trainers(user_id,bio,experience_years) VALUES (md5('perf-trainer')::uuid,'Benchmark',3);
INSERT INTO public.rooms(name,capacity) VALUES ('Benchmark hall',20);
INSERT INTO public.class_types(name,default_duration_minutes) VALUES ('Benchmark class',60);
INSERT INTO public.trainer_specializations(trainer_id,class_type_id)
SELECT md5('perf-trainer')::uuid,id FROM public.class_types WHERE name='Benchmark class';
INSERT INTO public.membership_plans(name,duration_days,visit_limit,freeze_days_limit,price)
VALUES ('Benchmark plan',181,20,0,5000);
INSERT INTO public.memberships(id,user_id,plan_id,purchased_price,purchased_duration_days,purchased_visit_limit,
    purchased_freeze_days_limit,visits_left,starts_at,expires_at,status,created_at)
SELECT md5('perf-member:'||n||':'||period)::uuid,md5('perf-client:'||n)::uuid,p.id,p.price,181,20,0,20,
       t.starts_at,t.starts_at+interval '181 days','expired',t.starts_at
FROM generate_series(1,:benchmark_clients) n CROSS JOIN generate_series(0,1) period
CROSS JOIN LATERAL (SELECT timestamptz '2026-01-01 00:00+00' + ((n-1)/(:benchmark_clients/100))*interval '1 day' - (1-period)*interval '181 days' AS starts_at) t
CROSS JOIN public.membership_plans p WHERE p.name='Benchmark plan';
INSERT INTO public.payments(id,membership_id,operation,amount,method,status,created_at)
SELECT md5('perf-payment:'||id::text)::uuid,id,'purchase',purchased_price,'card','succeeded',starts_at FROM public.memberships;
CREATE TEMP TABLE perf_sessions ON COMMIT DROP AS
SELECT n,md5('perf-session:'||n)::uuid AS id,
       timestamptz '2026-01-02 08:00+00'+(n/5)*interval '1 day'+(n%5)*interval '2 hours' AS starts_at
FROM generate_series(0,889) n;
INSERT INTO public.class_sessions(id,class_type_id,trainer_id,room_id,starts_at,ends_at,capacity,status,created_at)
SELECT s.id,k.id,md5('perf-trainer')::uuid,r.id,s.starts_at,s.starts_at+interval '1 hour',20,'completed',s.starts_at-interval '1 day'
FROM perf_sessions s CROSS JOIN public.class_types k CROSS JOIN public.rooms r
WHERE k.name='Benchmark class' AND r.name='Benchmark hall';
CREATE TEMP TABLE perf_bookings ON COMMIT DROP AS
SELECT md5('perf-booking:'||s.n||':'||j)::uuid AS id,s.id AS session_id,
       md5('perf-client:'||((s.n*20+j-1)%:benchmark_clients+1))::uuid AS user_id,
       md5('perf-member:'||((s.n*20+j-1)%:benchmark_clients+1)||':1')::uuid AS membership_id,
       s.starts_at,CASE WHEN j<=15 THEN 'attended' WHEN j<=18 THEN 'no_show' ELSE 'cancelled' END AS status
FROM perf_sessions s CROSS JOIN generate_series(1,20) j;
INSERT INTO public.class_bookings(id,session_id,user_id,membership_id,status,booked_at,cancelled_at)
SELECT id,session_id,user_id,membership_id,status,starts_at-interval '6 hours',
       CASE WHEN status='cancelled' THEN starts_at-interval '3 hours' END FROM perf_bookings;
INSERT INTO public.visits(id,booking_id,checked_in_at,checked_in_by)
SELECT md5('perf-visit:'||id::text)::uuid,id,starts_at,md5('perf-trainer')::uuid FROM perf_bookings WHERE status='attended';
INSERT INTO public.membership_usage(id,membership_id,booking_id,delta,reason,created_at)
SELECT md5('perf-debit:'||id::text)::uuid,membership_id,id,-1,
       CASE WHEN status='attended' THEN 'check_in' ELSE 'no_show' END,
       CASE WHEN status='attended' THEN starts_at ELSE starts_at+interval '61 minutes' END
FROM perf_bookings WHERE status IN ('attended','no_show');
UPDATE public.memberships m SET visits_left=m.purchased_visit_limit+u.delta FROM
    (SELECT membership_id,sum(delta) AS delta FROM public.membership_usage GROUP BY membership_id) u WHERE u.membership_id=m.id;
SELECT public.c_refresh_analytics_snapshot(md5('perf-admin')::uuid) AS refreshed_at;
DO $check$
BEGIN
    IF (SELECT count(*) FROM public.users)<>current_setting('fitness.benchmark_clients')::integer+2
        OR (SELECT count(*) FROM public.memberships)<>2*current_setting('fitness.benchmark_clients')::integer
        OR (SELECT count(*) FROM public.payments)<>2*current_setting('fitness.benchmark_clients')::integer OR (SELECT count(*) FROM public.class_sessions)<>890
        OR (SELECT count(*) FROM public.class_bookings)<>17800 OR (SELECT count(*) FROM public.visits)<>13350
        OR (SELECT count(*) FROM public.membership_usage)<>16020 THEN RAISE EXCEPTION 'Benchmark count mismatch'; END IF;
END $check$;
COMMIT;
ANALYZE;
SELECT 'Benchmark seed: PASS' AS result;
