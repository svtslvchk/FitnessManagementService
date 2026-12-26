-- Запускайте после seed_analytics_demo.sql в отдельной БД *_demo от её владельца.
-- Синтетические исторические записи добавляются напрямую, а не через API.
BEGIN;
SET LOCAL TIME ZONE 'UTC';
DO $guard$
BEGIN
    IF right(current_database(),5)<>'_demo' THEN RAISE EXCEPTION 'Attendance demo requires *_demo database'; END IF;
    IF NOT EXISTS (SELECT 1 FROM public.users WHERE id=md5('fitness-c-demo:admin')::uuid AND role='admin')
       OR NOT EXISTS (SELECT 1 FROM public.users WHERE id=md5('fitness-c-demo:trainer')::uuid AND role='trainer') THEN
        RAISE EXCEPTION 'Load stage 1 demo data first';
    END IF;
END; $guard$;
SELECT pg_advisory_xact_lock(506701,1);
CREATE TEMP TABLE c2_anchor ON COMMIT DROP AS
SELECT created_at+interval '180 days' AS ts FROM public.users WHERE id=md5('fitness-c-demo:admin')::uuid;
INSERT INTO public.users (id,full_name,email,password_hash,role,is_active,created_at)
SELECT md5('fitness-c2-demo:trainer:2')::uuid,'Demo Analytics Trainer 2','c2-demo-trainer@example.com',
       u.password_hash,'trainer',true,a.ts-interval '150 days'
FROM public.users u CROSS JOIN c2_anchor a WHERE u.id=md5('fitness-c-demo:trainer')::uuid
ON CONFLICT(id) DO NOTHING;
INSERT INTO public.trainers(user_id,bio,experience_years)
VALUES (md5('fitness-c-demo:trainer')::uuid,'Stage 2 demo',3),
       (md5('fitness-c2-demo:trainer:2')::uuid,'Stage 2 demo',5)
ON CONFLICT(user_id) DO NOTHING;
INSERT INTO public.rooms(name,capacity,description)
VALUES ('C2 Demo Hall A',4,'Stage 2 demo'),('C2 Demo Hall B',5,'Stage 2 demo') ON CONFLICT(name) DO NOTHING;
INSERT INTO public.class_types(name,default_duration_minutes,description)
VALUES ('C2 Demo Yoga',60,'Stage 2 demo'),('C2 Demo Strength',60,'Stage 2 demo') ON CONFLICT(name) DO NOTHING;
DO $guard$
BEGIN
    IF (SELECT count(*) FROM public.rooms WHERE name IN ('C2 Demo Hall A','C2 Demo Hall B') AND description='Stage 2 demo')<>2
       OR (SELECT count(*) FROM public.class_types WHERE name IN ('C2 Demo Yoga','C2 Demo Strength') AND description='Stage 2 demo')<>2 THEN
       RAISE EXCEPTION 'Stage 2 namespace conflict';
    END IF;
END; $guard$;
INSERT INTO public.trainer_specializations(trainer_id,class_type_id)
SELECT t.user_id,k.id FROM public.trainers t CROSS JOIN public.class_types k
WHERE t.user_id IN (md5('fitness-c-demo:trainer')::uuid,md5('fitness-c2-demo:trainer:2')::uuid)
AND k.name IN ('C2 Demo Yoga','C2 Demo Strength') ON CONFLICT DO NOTHING;
CREATE TEMP TABLE c2_sessions ON COMMIT DROP AS
SELECT md5('fitness-c2-demo:session:'||x.key)::uuid AS id,x.key,
       CASE WHEN x.trainer=1 THEN md5('fitness-c-demo:trainer')::uuid ELSE md5('fitness-c2-demo:trainer:2')::uuid END AS trainer_id,
       r.id AS room_id,k.id AS class_type_id,a.ts+x.day_offset*interval '1 day'+x.hour*interval '1 hour' AS starts_at,
       a.ts+x.day_offset*interval '1 day'+(x.hour+1)*interval '1 hour' AS ends_at,r.capacity,x.status
FROM (VALUES ('a',1,'A','Yoga',-7,18,'completed'),('b',2,'B','Strength',-4,9,'completed'),
    ('c',1,'A','Yoga',-1,18,'completed'),('d',2,'B','Strength',1,9,'scheduled'),
    ('e',1,'A','Yoga',2,18,'cancelled'),('f',2,'B','Yoga',-3,9,'completed')) x(key,trainer,hall,kind,day_offset,hour,status)
JOIN public.rooms r ON r.name='C2 Demo Hall '||x.hall
JOIN public.class_types k ON k.name='C2 Demo '||x.kind CROSS JOIN c2_anchor a;
INSERT INTO public.class_sessions(id,trainer_id,room_id,class_type_id,starts_at,ends_at,capacity,status,created_at)
SELECT id,trainer_id,room_id,class_type_id,starts_at,ends_at,capacity,status,least(starts_at-interval '1 day',(SELECT ts-interval '1 day' FROM c2_anchor))
FROM c2_sessions WHERE true ON CONFLICT(id) DO NOTHING;
CREATE TEMP TABLE c2_bookings ON COMMIT DROP AS
SELECT md5('fitness-c2-demo:booking:'||x.session_key||':'||x.client_no)::uuid AS id,
       s.id AS session_id, m.user_id,m.id AS membership_id,x.status,
       least(s.starts_at-interval '2 hours',a.ts) AS booked_at,
       CASE WHEN x.status IN ('cancelled','cancelled_by_club') THEN least(s.starts_at-interval '1 hour',a.ts+interval '1 minute') END AS cancelled_at,
       s.starts_at,s.ends_at,s.trainer_id,x.compensate
FROM (VALUES ('a',1,'1-new','attended',false),('a',4,'4-expiring','no_show',true),('a',6,'6-live','cancelled',false),
 ('b',1,'1-new','attended',false),('b',6,'6-live','attended',false),('b',4,'4-expiring','cancelled',false),
 ('c',10,'10-live','attended',false),('c',6,'6-live','no_show',false),('c',4,'4-expiring','attended',false),
 ('d',1,'1-new','booked',false),('d',10,'10-live','booked',false),('e',1,'1-new','cancelled_by_club',false))
 x(session_key,client_no,membership_key,status,compensate)
JOIN c2_sessions s ON s.key=x.session_key
JOIN public.memberships m ON m.id=md5('fitness-c-demo:membership:'||x.membership_key)::uuid
    AND m.user_id=md5('fitness-c-demo:client:'||x.client_no)::uuid CROSS JOIN c2_anchor a;
DO $guard$
BEGIN
    IF (SELECT count(*) FROM c2_bookings)<>12 THEN RAISE EXCEPTION 'Stage 1 membership fixtures missing'; END IF;
END; $guard$;
INSERT INTO public.class_bookings(id,session_id,user_id,membership_id,status,booked_at,cancelled_at)
SELECT id,session_id,user_id,membership_id,status,booked_at,cancelled_at FROM c2_bookings WHERE true ON CONFLICT(id) DO NOTHING;
INSERT INTO public.visits(id,booking_id,checked_in_at,checked_in_by)
SELECT md5('fitness-c2-demo:visit:'||id::text)::uuid,id,starts_at,trainer_id FROM c2_bookings
WHERE status='attended' ON CONFLICT(id) DO NOTHING;
-- К существующим остаткам применяются только вновь добавленные изменения журнала.
-- Повторный запуск не добавляет списания или компенсации и не меняет остатки повторно.
WITH added AS (
    INSERT INTO public.membership_usage(id,membership_id,booking_id,delta,reason,created_at)
    SELECT md5('fitness-c2-demo:debit:'||id::text)::uuid,membership_id,id,-1,
        CASE WHEN status='attended' THEN 'check_in' ELSE 'no_show' END,
        CASE WHEN status='attended' THEN starts_at ELSE ends_at+interval '1 minute' END
    FROM c2_bookings WHERE status IN ('attended','no_show') ON CONFLICT(id) DO NOTHING RETURNING membership_id,delta
), totals AS (SELECT membership_id,sum(delta) AS delta FROM added GROUP BY membership_id)
UPDATE public.memberships m SET visits_left=m.visits_left+t.delta FROM totals t WHERE m.id=t.membership_id;
WITH added AS (
    INSERT INTO public.membership_usage(id,membership_id,booking_id,delta,reason,compensates_usage_id,created_at)
    SELECT md5('fitness-c2-demo:credit:'||id::text)::uuid,membership_id,id,1,'admin_correction',
        md5('fitness-c2-demo:debit:'||id::text)::uuid,ends_at+interval '2 hours'
    FROM c2_bookings WHERE compensate ON CONFLICT(id) DO NOTHING RETURNING membership_id,delta
), totals AS (SELECT membership_id,sum(delta) AS delta FROM added GROUP BY membership_id)
UPDATE public.memberships m SET visits_left=m.visits_left+t.delta FROM totals t WHERE m.id=t.membership_id;
SELECT count(*) AS seeded_sessions FROM c2_sessions;
COMMIT;
