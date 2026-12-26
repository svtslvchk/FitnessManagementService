"""Атомарная покупка абонемента через роль приложения."""

from alembic import op

revision = "cb8e4a126f01"
down_revision = "b006b006b006"
branch_labels = None
depends_on = None

_SIGNATURE = "public.purchase_membership(uuid, bigint, text)"


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION public.purchase_membership(
            p_client uuid, p_plan bigint, p_method text
        ) RETURNS TABLE(membership_id uuid, payment_id uuid)
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $f$
        DECLARE
            v_old public.memberships%ROWTYPE;
            v_plan public.membership_plans%ROWTYPE;
            v_status text;
            v_at timestamptz;
            v_end timestamptz;
            v_membership_id uuid;
            v_payment_id uuid;
        BEGIN
            IF p_method IS NULL OR p_method NOT IN ('cash', 'card') THEN
                RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'Invalid payment method';
            END IF;

            -- Общий порядок блокировок с операциями жизненного цикла: пользователь, затем абонемент.
            PERFORM 1 FROM public.users u
                WHERE u.id = p_client AND u.role = 'client' AND u.is_active
                FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM101', MESSAGE = 'Active client required';
            END IF;

            SELECT m.* INTO v_old FROM public.memberships m
                WHERE m.user_id = p_client AND m.status IN ('active', 'frozen')
                FOR UPDATE;

            -- Блокируем тариф, чтобы конкурентное изменение цены или параметров не повлияло на снимок.
            SELECT p.* INTO v_plan FROM public.membership_plans p
                WHERE p.id = p_plan FOR SHARE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM102', MESSAGE = 'Membership plan not found';
            END IF;
            IF NOT v_plan.is_active THEN
                RAISE EXCEPTION USING ERRCODE = 'FM103', MESSAGE = 'Membership plan is inactive';
            END IF;

            v_at := clock_timestamp();
            IF v_old.id IS NOT NULL THEN
                v_status := public.membership_effective_status(v_old, v_at);
                IF v_status IN ('active', 'frozen') THEN
                    RAISE EXCEPTION USING ERRCODE = 'FM104', MESSAGE = 'A live membership already exists';
                END IF;
                UPDATE public.memberships m SET status = v_status WHERE m.id = v_old.id;
            END IF;

            -- Даты должны быть представимы как в PostgreSQL, так и в Python datetime.
            IF v_plan.duration_days > extract(epoch FROM (
                TIMESTAMPTZ '9999-12-31 23:59:59.999999+00' - v_at
            )) / 86400 THEN
                RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'Membership duration is out of range';
            END IF;
            v_end := v_at + v_plan.duration_days * INTERVAL '24 hours';
            INSERT INTO public.memberships (
                user_id, plan_id, purchased_price, purchased_duration_days,
                purchased_visit_limit, purchased_freeze_days_limit, visits_left,
                starts_at, expires_at, status
            ) VALUES (
                p_client, p_plan, v_plan.price, v_plan.duration_days,
                v_plan.visit_limit, v_plan.freeze_days_limit, v_plan.visit_limit,
                v_at, v_end, 'active'
            ) RETURNING id INTO v_membership_id;

            INSERT INTO public.payments (
                membership_id, operation, amount, method, status
            ) VALUES (
                v_membership_id, 'purchase', v_plan.price, p_method, 'succeeded'
            ) RETURNING id INTO v_payment_id;

            -- Исключения не подавляются, транзакция не фиксируется: ошибка оплаты откатывает обе записи
            -- и изменения предыдущего абонемента в транзакции вызывающего кода.
            RETURN QUERY SELECT v_membership_id, v_payment_id;
        END;
        $f$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_SIGNATURE} TO fitness_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_SIGNATURE}")
