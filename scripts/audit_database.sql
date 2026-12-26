-- Проверка системного каталога и инвариантов без изменения данных в отдельной БД *_demo или *_test.
-- Запускается от администратора БД; идентификаторы записей и персональные данные не выводятся.
\set ON_ERROR_STOP on
\pset pager off
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '60s';
DO $guard$
BEGIN
    IF current_database() !~ '(_demo|_test)$' THEN
        RAISE EXCEPTION 'Use an isolated *_demo or *_test database';
    END IF;
END $guard$;
\echo === Database and revision ===
SELECT current_database(), current_user, current_setting('server_version') AS server_version;
TABLE public.alembic_version;
\echo === Constraints, foreign keys and delete policies ===
SELECT t.relname AS relation, c.conname, c.contype, c.convalidated,
       CASE c.confdeltype WHEN 'r' THEN 'RESTRICT' WHEN 'a' THEN 'NO ACTION'
           WHEN 'c' THEN 'CASCADE' WHEN 'n' THEN 'SET NULL' WHEN 'd' THEN 'SET DEFAULT' END AS on_delete,
       pg_get_constraintdef(c.oid) AS definition
FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='public'
ORDER BY t.relname,c.contype,c.conname;
\echo === Required critical objects (presence and validity) ===
WITH required(kind,name) AS (VALUES
    ('constraint','fk_booking_owned_membership'),('constraint','fk_usage_booking_membership'),
    ('constraint','fk_session_trainer_specialization'),('constraint','ex_room_session_overlap'),
    ('constraint','ex_trainer_session_overlap'),('constraint','ex_freeze_overlap'),
    ('constraint','uq_usage_booking_reason'),('constraint','ck_usage_reason_delta'),
    ('index','ux_memberships_one_live_per_user'),('index','ux_usage_one_debit_per_booking'),
    ('index','ux_active_booking_per_user_session'),('index','ux_successful_purchase_per_membership'),
    ('index','ux_successful_refund_per_membership'),('index','ux_c_analytics_monthly_snapshot_month'),
    ('function','purchase_membership(uuid,bigint,text)'),('function','change_membership_plan_price(bigint,numeric,uuid)'),
    ('function','debit_membership_visit(uuid)'),('function','c_refresh_analytics_snapshot(uuid)')
)
SELECT kind,name,CASE WHEN CASE kind
    WHEN 'constraint' THEN EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
        JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='public' AND c.conname=required.name AND c.convalidated)
    WHEN 'index' THEN EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname=required.name AND i.indisvalid AND i.indisunique)
    WHEN 'function' THEN to_regprocedure('public.'||name) IS NOT NULL END THEN 'PASS' ELSE 'REVIEW' END AS result
FROM required ORDER BY kind,name;
\echo === Indexes and sizes ===
SELECT t.relname AS relation, i.relname AS index_name, x.indisunique, x.indisvalid,
       pg_size_pretty(pg_relation_size(i.oid)) AS size, pg_get_indexdef(i.oid) AS definition
FROM pg_index x JOIN pg_class t ON t.oid=x.indrelid JOIN pg_class i ON i.oid=x.indexrelid
JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='public'
ORDER BY t.relname,i.relname;
\echo === Approximate row counts (planner statistics) ===
SELECT relname,n_live_tup,last_analyze,last_autoanalyze FROM pg_stat_user_tables
WHERE schemaname='public' ORDER BY relname;
\echo === Integrity checks: all violation counts should be zero ===
WITH checks AS (
    SELECT 'unvalidated_constraints' AS check_name,count(*) AS violations FROM pg_constraint c
        JOIN pg_class t ON t.oid=c.conrelid JOIN pg_namespace n ON n.oid=t.relnamespace
        WHERE n.nspname='public' AND NOT c.convalidated
    UNION ALL SELECT 'invalid_indexes',count(*) FROM pg_index i JOIN pg_class t ON t.oid=i.indrelid
        JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='public' AND NOT i.indisvalid
    UNION ALL SELECT 'membership_balance_vs_ledger',count(*) FROM public.memberships m
        LEFT JOIN (SELECT membership_id,sum(delta) AS delta FROM public.membership_usage GROUP BY membership_id) u
        ON u.membership_id=m.id WHERE m.visits_left<>m.purchased_visit_limit+coalesce(u.delta,0)
    UNION ALL SELECT 'reserved_visits_exceed_balance',count(*) FROM public.memberships m JOIN
        (SELECT membership_id,count(*) AS reserved FROM public.class_bookings WHERE status='booked' GROUP BY membership_id) b
        ON b.membership_id=m.id WHERE b.reserved>m.visits_left
    UNION ALL SELECT 'booking_owner_mismatch',count(*) FROM public.class_bookings b JOIN public.memberships m ON m.id=b.membership_id
        WHERE b.user_id<>m.user_id
    UNION ALL SELECT 'usage_booking_membership_mismatch',count(*) FROM public.membership_usage u JOIN public.class_bookings b ON b.id=u.booking_id
        WHERE u.membership_id<>b.membership_id
    UNION ALL SELECT 'invalid_compensation_target',count(*) FROM public.membership_usage u
        LEFT JOIN public.membership_usage d ON d.id=u.compensates_usage_id WHERE u.delta=1 AND
        (d.id IS NULL OR d.delta<>-1 OR d.booking_id<>u.booking_id OR d.membership_id<>u.membership_id)
    UNION ALL SELECT 'visit_booking_status_mismatch',count(*) FROM public.visits v JOIN public.class_bookings b ON b.id=v.booking_id
        WHERE b.status<>'attended'
    UNION ALL SELECT 'attended_without_visit',count(*) FROM public.class_bookings b WHERE b.status='attended'
        AND NOT EXISTS (SELECT 1 FROM public.visits v WHERE v.booking_id=b.id)
    UNION ALL SELECT 'closed_booking_without_debit',count(*) FROM public.class_bookings b WHERE b.status IN ('attended','no_show')
        AND NOT EXISTS (SELECT 1 FROM public.membership_usage u WHERE u.booking_id=b.id AND u.delta=-1
        AND u.reason=CASE b.status WHEN 'attended' THEN 'check_in' ELSE 'no_show' END)
    UNION ALL SELECT 'open_or_cancelled_booking_with_debit',count(*) FROM public.class_bookings b WHERE b.status IN ('booked','cancelled','cancelled_by_club')
        AND EXISTS (SELECT 1 FROM public.membership_usage u WHERE u.booking_id=b.id AND u.delta=-1)
    UNION ALL SELECT 'session_capacity_exceeded',count(*) FROM public.class_sessions s JOIN
        (SELECT session_id,count(*) AS reserved FROM public.class_bookings WHERE status IN ('booked','attended','no_show') GROUP BY session_id) b
        ON b.session_id=s.id WHERE b.reserved>s.capacity
    UNION ALL SELECT 'future_session_exceeds_room_capacity',count(*) FROM public.class_sessions s JOIN public.rooms r ON r.id=s.room_id
        WHERE s.status='scheduled' AND s.starts_at>statement_timestamp() AND s.capacity>r.capacity
    UNION ALL SELECT 'multiple_stored_live_memberships',count(*) FROM
        (SELECT user_id FROM public.memberships WHERE status IN ('active','frozen') GROUP BY user_id HAVING count(*)>1) q
    UNION ALL SELECT 'multiple_debits_per_booking',count(*) FROM
        (SELECT booking_id FROM public.membership_usage WHERE delta=-1 GROUP BY booking_id HAVING count(*)>1) q
    UNION ALL SELECT 'visit_checkin_outside_window',count(*) FROM public.visits v JOIN public.class_bookings b ON b.id=v.booking_id
        JOIN public.class_sessions s ON s.id=b.session_id WHERE v.checked_in_at<s.starts_at-interval '15 minutes' OR v.checked_in_at>s.ends_at
    UNION ALL SELECT 'overlapping_open_bookings',count(*) FROM public.class_bookings b1 JOIN public.class_bookings b2
        ON b1.user_id=b2.user_id AND b1.id<b2.id AND b1.status='booked' AND b2.status='booked'
        JOIN public.class_sessions s1 ON s1.id=b1.session_id JOIN public.class_sessions s2 ON s2.id=b2.session_id
        WHERE tstzrange(s1.starts_at,s1.ends_at,'[)') && tstzrange(s2.starts_at,s2.ends_at,'[)')
)
SELECT check_name,violations,CASE WHEN violations=0 THEN 'PASS' ELSE 'REVIEW' END AS result FROM checks ORDER BY check_name;
\echo === Application role attributes ===
SELECT rolname,rolsuper,rolcreaterole,rolcreatedb,rolreplication,rolbypassrls FROM pg_roles
WHERE rolname IN ('fitness_app','fitness_migrator') ORDER BY rolname;
SELECT pg_has_role('fitness_app','fitness_migrator','MEMBER') AS app_is_migrator_member,
       has_schema_privilege('fitness_app','public','CREATE') AS app_can_create_in_public,
       has_database_privilege('fitness_app',current_database(),'CREATE') AS app_can_create_schema;
\echo === Effective table and column privileges ===
SELECT c.relname, c.relkind, pg_get_userbyid(c.relowner) AS owner,
       has_table_privilege('fitness_app',c.oid,'SELECT') AS read_all,
       has_any_column_privilege('fitness_app',c.oid,'INSERT') AS insert_any,
       has_any_column_privilege('fitness_app',c.oid,'UPDATE') AS update_any,
       has_table_privilege('fitness_app',c.oid,'DELETE') AS delete_rows,
       has_table_privilege('fitness_app',c.oid,'TRUNCATE') AS truncate_rows
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m') ORDER BY c.relname;
SELECT c.relname,a.attname,has_column_privilege('fitness_app',c.oid,a.attnum,'INSERT') AS can_insert,
       has_column_privilege('fitness_app',c.oid,a.attnum,'UPDATE') AS can_update
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid
WHERE n.nspname='public' AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped
AND (has_column_privilege('fitness_app',c.oid,a.attnum,'INSERT') OR has_column_privilege('fitness_app',c.oid,a.attnum,'UPDATE'))
ORDER BY c.relname,a.attnum;
\echo === Security definer functions and grants (extension functions excluded) ===
SELECT p.oid::regprocedure AS signature,p.prosecdef,pg_get_userbyid(p.proowner) AS owner,p.proconfig,
       has_function_privilege('fitness_app',p.oid,'EXECUTE') AS app_execute,
       EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
               WHERE a.grantee=0 AND a.privilege_type='EXECUTE') AS public_execute
FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.prosecdef
AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_proc'::regclass AND d.objid=p.oid AND d.deptype='e')
ORDER BY p.proname;
\echo === Default privileges ===
SELECT pg_get_userbyid(defaclrole) AS owner, defaclnamespace::regnamespace AS schema_name,defaclobjtype,defaclacl
FROM pg_default_acl ORDER BY owner,schema_name,defaclobjtype;
\echo === Critical protected permissions: all must be PASS ===
WITH checks AS (
    SELECT 'app_is_not_superuser_or_admin' AS check_name, NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls) AS ok
        FROM pg_roles WHERE rolname='fitness_app'
    UNION ALL SELECT 'app_not_migrator_member',NOT pg_has_role('fitness_app','fitness_migrator','MEMBER')
    UNION ALL SELECT 'app_no_create_public',NOT has_schema_privilege('fitness_app','public','CREATE')
    UNION ALL SELECT 'app_no_create_schema',NOT has_database_privilege('fitness_app',current_database(),'CREATE')
    UNION ALL SELECT 'no_direct_plan_price_update',NOT has_column_privilege('fitness_app','public.membership_plans','price','UPDATE')
    UNION ALL SELECT 'no_direct_user_role_update',NOT has_column_privilege('fitness_app','public.users','role','UPDATE')
    UNION ALL SELECT 'protected_table_no_write:'||t.relname,
        NOT (has_any_column_privilege('fitness_app',t.oid,'INSERT') OR has_any_column_privilege('fitness_app',t.oid,'UPDATE')
             OR has_table_privilege('fitness_app',t.oid,'DELETE') OR has_table_privilege('fitness_app',t.oid,'TRUNCATE'))
        FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='public' AND
        (t.relname IN ('memberships','payments','membership_usage','plan_price_history','membership_freezes','alembic_version') OR t.relname LIKE 'c_analytics_%')
        AND t.relkind IN ('r','v','m')
    UNION ALL SELECT 'analytics_read:'||t.relname,has_table_privilege('fitness_app',t.oid,'SELECT')
        FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='public' AND t.relname LIKE 'c_analytics_%'
        AND t.relkind IN ('r','v','m')
    UNION ALL SELECT 'function_guard:'||p.oid::regprocedure::text,
        p.prosecdef AND has_function_privilege('fitness_app',p.oid,'EXECUTE') AND
        coalesce(p.proconfig @> ARRAY['search_path=pg_catalog, pg_temp'],false) AND NOT EXISTS (
            SELECT 1 FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname IN
        ('purchase_membership','change_membership_plan_price','debit_membership_visit','c_refresh_analytics_snapshot')
)
SELECT check_name,CASE WHEN ok THEN 'PASS' ELSE 'REVIEW' END AS result FROM checks ORDER BY check_name;
ROLLBACK;
