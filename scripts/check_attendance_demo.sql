-- Проверка сразу после seed_attendance_demo.sql, до изменения контрольных данных.
DO $check$
DECLARE
    n bigint;
    v bigint;
    c bigint;
    net bigint;
BEGIN
    IF right(current_database(),5)<>'_demo' THEN RAISE EXCEPTION 'Use *_demo database'; END IF;
    SELECT count(*),sum(attended),sum(reserved) INTO n,v,c FROM public.c_analytics_session_facts f
    JOIN public.rooms r ON r.id=f.room_id WHERE r.name LIKE 'C2 Demo Hall %';
    IF (n,v,c) IS DISTINCT FROM (6::bigint,5::bigint,9::bigint) THEN RAISE EXCEPTION 'Session totals %, %, %',n,v,c; END IF;
    SELECT count(*),count(*) FILTER(WHERE b.status='no_show'),count(*) FILTER(WHERE b.status IN ('cancelled','cancelled_by_club'))
    INTO n,v,c FROM public.c_analytics_booking_facts b JOIN public.rooms r ON r.id=b.room_id WHERE r.name LIKE 'C2 Demo Hall %';
    IF (n,v,c) IS DISTINCT FROM (12::bigint,2::bigint,3::bigint) THEN RAISE EXCEPTION 'Booking totals %, %, %',n,v,c; END IF;
    SELECT count(*) FILTER(WHERE delta=-1),count(*) FILTER(WHERE delta=1),-sum(delta) INTO n,c,net
    FROM public.c_analytics_usage_facts f JOIN public.rooms r ON r.id=f.room_id WHERE r.name LIKE 'C2 Demo Hall %';
    IF (n,c,net) IS DISTINCT FROM (7::bigint,1::bigint,6::bigint) THEN RAISE EXCEPTION 'Usage totals %, %, %',n,c,net; END IF;
    SELECT count(*) INTO n FROM public.c_analytics_visit_facts f JOIN public.rooms r ON r.id=f.room_id WHERE r.name LIKE 'C2 Demo Hall %';
    IF n<>5 THEN RAISE EXCEPTION 'Visit total %',n; END IF;
    IF EXISTS (SELECT 1 FROM public.memberships m WHERE m.id IN (
        md5('fitness-c-demo:membership:1-new')::uuid,md5('fitness-c-demo:membership:4-expiring')::uuid,
        md5('fitness-c-demo:membership:6-live')::uuid,md5('fitness-c-demo:membership:10-live')::uuid)
        AND m.visits_left <> m.purchased_visit_limit+coalesce((SELECT sum(u.delta) FROM public.membership_usage u WHERE u.membership_id=m.id),0))
    THEN RAISE EXCEPTION 'Membership balance differs from ledger'; END IF;
END; $check$;
SELECT 'Stage 2 demo counts and ledger: PASS' AS result;
