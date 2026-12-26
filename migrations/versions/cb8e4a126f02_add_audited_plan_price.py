"""Аудит изменения цен тарифов и защита истории цен триггером."""

from alembic import op

revision = "cb8e4a126f02"
down_revision = "cb8e4a126f01"
branch_labels = None
depends_on = None

_SIGNATURE = "public.change_membership_plan_price(bigint, numeric, uuid)"
_TRIGGER_FUNCTION = "public.record_membership_plan_price_change()"


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION public.record_membership_plan_price_change()
        RETURNS trigger LANGUAGE plpgsql
        SET search_path = pg_catalog, pg_temp
        AS $f$
        DECLARE
            v_actor uuid;
        BEGIN
            IF OLD.price IS NOT DISTINCT FROM NEW.price THEN
                RETURN NEW;
            END IF;
            v_actor := NULLIF(current_setting('fitness.price_changed_by', true), '')::uuid;
            -- При административном UPDATE от владельца или мигратора нет пользователя приложения.
            -- Изменение цены всё равно записывается; поле changed_by допускает NULL.
            IF v_actor IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.users u
                WHERE u.id = v_actor AND u.role = 'admin' AND u.is_active
            ) THEN
                RAISE EXCEPTION USING ERRCODE = '42501',
                    MESSAGE = 'Invalid administrator in price change context';
            END IF;
            INSERT INTO public.plan_price_history (
                plan_id, old_price, new_price, changed_by, changed_at
            ) VALUES (NEW.id, OLD.price, NEW.price, v_actor, clock_timestamp());
            RETURN NEW;
        END;
        $f$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {_TRIGGER_FUNCTION} FROM PUBLIC")
    op.execute("""
        CREATE TRIGGER trg_record_membership_plan_price_change
        AFTER UPDATE OF price ON public.membership_plans
        FOR EACH ROW WHEN (OLD.price IS DISTINCT FROM NEW.price)
        EXECUTE FUNCTION public.record_membership_plan_price_change()
    """)
    op.execute("""
        CREATE FUNCTION public.change_membership_plan_price(
            p_plan bigint, p_price numeric, p_admin uuid
        ) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $f$
        DECLARE
            v_price numeric;
            v_previous_actor text;
        BEGIN
            -- Из API приходит numeric без ограничения точности; запрещаем округление и переполнение.
            IF p_price IS NULL OR p_price::text IN ('NaN', 'Infinity', '-Infinity')
               OR p_price <= 0 OR p_price > 9999999999.99
               OR p_price <> round(p_price, 2) THEN
                RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'Invalid plan price';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM public.users u
                WHERE u.id = p_admin AND u.role = 'admin' AND u.is_active
            ) THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'Active administrator required';
            END IF;
            SELECT p.price INTO v_price FROM public.membership_plans p
                WHERE p.id = p_plan FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'Membership plan not found';
            END IF;
            IF v_price = p_price THEN
                RETURN;
            END IF;

            -- Роль приложения не может напрямую изменить цену; триггер фиксирует автора
            -- этой операции, после чего восстанавливается предыдущий контекст транзакции.
            v_previous_actor := current_setting('fitness.price_changed_by', true);
            PERFORM set_config('fitness.price_changed_by', p_admin::text, true);
            UPDATE public.membership_plans p SET price = p_price WHERE p.id = p_plan;
            PERFORM set_config('fitness.price_changed_by', coalesce(v_previous_actor, ''), true);
        END;
        $f$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_SIGNATURE} TO fitness_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_SIGNATURE}")
    op.execute("DROP TRIGGER trg_record_membership_plan_price_change ON public.membership_plans")
    op.execute(f"DROP FUNCTION {_TRIGGER_FUNCTION}")
