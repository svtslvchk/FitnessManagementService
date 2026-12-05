WITH created_membership AS (
    INSERT INTO public.memberships (
        user_id, plan_id, purchased_price, purchased_duration_days, purchased_visit_limit,
        purchased_freeze_days_limit, visits_left, starts_at, expires_at, status
    )
    SELECT u.id, p.id, p.price, p.duration_days, p.visit_limit, p.freeze_days_limit,
        p.visit_limit, statement_timestamp(),
        statement_timestamp() + p.duration_days * INTERVAL '24 hours', 'active'
    FROM public.users u
    CROSS JOIN public.membership_plans p
    WHERE u.email = :'client_email'
      AND u.email LIKE 'swagger-lifecycle-%@example.com'
      AND u.role = 'client'
      AND u.is_active
      AND p.id = :'plan_id'::bigint
      AND p.is_active
      AND NOT EXISTS (SELECT 1 FROM public.memberships m WHERE m.user_id = u.id)
    ON CONFLICT (user_id) WHERE status IN ('active', 'frozen') DO NOTHING
    RETURNING id, purchased_price
), created_payment AS (
    INSERT INTO public.payments (membership_id, operation, amount, method, status)
    SELECT id, 'purchase', purchased_price, 'card', 'succeeded' FROM created_membership
    RETURNING id, membership_id, amount
)
SELECT membership_id, id AS payment_id, amount FROM created_payment;
