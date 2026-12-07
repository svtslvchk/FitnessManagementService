WITH fixture AS MATERIALIZED (
    SELECT u.id AS user_id, gen_random_uuid() AS suffix, statement_timestamp() AS created_at
    FROM public.users u
    WHERE u.email = :'client_email'
      AND u.email LIKE 'swagger-usage-%@example.com'
      AND u.role = 'client' AND u.is_active
      AND NOT EXISTS (SELECT 1 FROM public.memberships m WHERE m.user_id = u.id)
), plan AS (
    INSERT INTO public.membership_plans (name, duration_days, visit_limit, freeze_days_limit, price)
    SELECT 'Swagger usage ' || suffix, 30, 1, 0, 1000 FROM fixture
    RETURNING id, price
), trainer_user AS (
    INSERT INTO public.users (full_name, email, password_hash, role, is_active)
    SELECT 'Swagger usage trainer', 'swagger-usage-trainer-' || suffix || '@example.com',
        'unused-swagger-usage-fixture', 'trainer', false
    FROM fixture
    RETURNING id
), trainer AS (
    INSERT INTO public.trainers (user_id) SELECT id FROM trainer_user
    RETURNING user_id
), room AS (
    INSERT INTO public.rooms (name, capacity)
    SELECT 'Swagger usage ' || suffix, 4 FROM fixture
    RETURNING id
), class_type AS (
    INSERT INTO public.class_types (name, default_duration_minutes)
    SELECT 'Swagger usage ' || suffix, 30 FROM fixture
    RETURNING id
), specialization AS (
    INSERT INTO public.trainer_specializations (trainer_id, class_type_id)
    SELECT trainer.user_id, class_type.id FROM trainer CROSS JOIN class_type
    RETURNING trainer_id, class_type_id
), session AS (
    INSERT INTO public.class_sessions (trainer_id, class_type_id, room_id, starts_at, ends_at, capacity, status)
    SELECT trainer_id, class_type_id, room.id,
        created_at - INTERVAL '2 hours', created_at - INTERVAL '90 minutes', 4, 'completed'
    FROM fixture CROSS JOIN specialization CROSS JOIN room
    RETURNING id
), membership AS (
    INSERT INTO public.memberships (
        user_id, plan_id, purchased_price, purchased_duration_days, purchased_visit_limit,
        purchased_freeze_days_limit, visits_left, starts_at, expires_at, status
    )
    SELECT user_id, plan.id, plan.price, 30, 1, 0, 0,
        created_at - INTERVAL '1 day', created_at + INTERVAL '29 days', 'exhausted'
    FROM fixture CROSS JOIN plan
    RETURNING id, user_id, purchased_price
), purchase AS (
    INSERT INTO public.payments (membership_id, operation, amount, method, status)
    SELECT id, 'purchase', purchased_price, 'card', 'succeeded' FROM membership
), booking AS (
    INSERT INTO public.class_bookings (membership_id, user_id, session_id, status, booked_at)
    SELECT membership.id, membership.user_id, session.id, 'no_show', created_at - INTERVAL '1 day'
    FROM fixture CROSS JOIN membership CROSS JOIN session
    RETURNING id, membership_id
), debit AS (
    INSERT INTO public.membership_usage (membership_id, booking_id, delta, reason)
    SELECT membership_id, id, -1, 'no_show' FROM booking
    RETURNING id, membership_id, booking_id
)
SELECT membership_id, booking_id, id AS debit_id FROM debit;
