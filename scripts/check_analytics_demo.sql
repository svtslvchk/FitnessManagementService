-- Проверка сразу после наполнения БД, до изменения демонстрационных данных через Swagger.
DO $check$
DECLARE
    v_count bigint;
    v_gross numeric;
    v_refund numeric;
    v_net numeric;
BEGIN
    IF right(current_database(), 5) <> '_demo' THEN
        RAISE EXCEPTION 'Use the dedicated demo database';
    END IF;
    SELECT count(*) INTO v_count FROM public.users WHERE email LIKE 'c-demo-%@example.com';
    IF v_count <> 12 THEN RAISE EXCEPTION 'Expected 12 demo users, got %', v_count; END IF;
    SELECT count(*) INTO v_count FROM public.membership_plans WHERE name IN ('C Demo Standard','C Demo Premium');
    IF v_count <> 2 THEN RAISE EXCEPTION 'Expected 2 demo plans, got %', v_count; END IF;
    SELECT count(*) INTO v_count FROM public.plan_price_history h JOIN public.membership_plans p ON p.id=h.plan_id
    WHERE p.name IN ('C Demo Standard','C Demo Premium');
    IF v_count <> 3 THEN RAISE EXCEPTION 'Expected 3 price changes, got %', v_count; END IF;
    SELECT count(*) INTO v_count FROM public.memberships m JOIN public.users u ON u.id=m.user_id
    WHERE u.email LIKE 'c-demo-client-%@example.com';
    IF v_count <> 12 THEN RAISE EXCEPTION 'Expected 12 memberships, got %', v_count; END IF;
    SELECT count(*) INTO v_count FROM public.payments p JOIN public.memberships m ON m.id=p.membership_id
    JOIN public.users u ON u.id=m.user_id WHERE u.email LIKE 'c-demo-client-%@example.com';
    IF v_count <> 14 THEN RAISE EXCEPTION 'Expected 14 payments, got %', v_count; END IF;
    SELECT count(*) FILTER (WHERE f.operation='purchase'),
           sum(f.amount) FILTER (WHERE f.operation='purchase'),
           sum(f.amount) FILTER (WHERE f.operation='refund'), sum(f.net_amount)
    INTO v_count, v_gross, v_refund, v_net
    FROM public.c_analytics_financial_events f JOIN public.users u ON u.id=f.user_id
    WHERE u.email LIKE 'c-demo-client-%@example.com';
    IF v_count <> 12 OR v_gross IS DISTINCT FROM 42100::numeric
        OR v_refund IS DISTINCT FROM 5000::numeric OR v_net IS DISTINCT FROM 37100::numeric THEN
        RAISE EXCEPTION 'Unexpected demo totals: purchases %, gross %, refunds %, net %',v_count,v_gross,v_refund,v_net;
    END IF;
END;
$check$;
SELECT 'Demo counts and totals: PASS' AS result;
