-- Определения таблиц и их индексов для ознакомления с моделью.
-- Схема соответствует структуре таблиц исходной и аналитических миграций.
-- Функции, триггеры, представления и права устанавливаются через Alembic.
-- Для развёртывания используйте миграции, а не этот справочный SQL-файл.
-- Не запускайте поверх существующей базы данных.

BEGIN;

SET LOCAL search_path TO public;

CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name varchar(200) NOT NULL,
    email varchar(255) NOT NULL UNIQUE,
    password_hash text NOT NULL,
    role varchar(20) NOT NULL
        CHECK (role IN ('client', 'trainer', 'admin')),
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_users_email_lowercase
        CHECK (email = lower(email))
);

CREATE TABLE trainers (
    user_id uuid PRIMARY KEY
        REFERENCES users(id) ON DELETE RESTRICT,
    bio text,
    experience_years integer NOT NULL DEFAULT 0
        CHECK (experience_years >= 0),
    is_available boolean NOT NULL DEFAULT true
);

CREATE TABLE membership_plans (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name varchar(120) NOT NULL UNIQUE,
    description text,
    duration_days integer NOT NULL CHECK (duration_days > 0),
    visit_limit integer NOT NULL CHECK (visit_limit > 0),
    freeze_days_limit integer NOT NULL DEFAULT 0
        CHECK (freeze_days_limit >= 0),
    price numeric(12,2) NOT NULL CHECK (price > 0),
    is_active boolean NOT NULL DEFAULT true
);

CREATE TABLE memberships (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL
        REFERENCES users(id) ON DELETE RESTRICT,
    plan_id bigint NOT NULL
        REFERENCES membership_plans(id) ON DELETE RESTRICT,
    purchased_price numeric(12,2) NOT NULL
        CHECK (purchased_price > 0),
    purchased_duration_days integer NOT NULL
        CHECK (purchased_duration_days > 0),
    purchased_visit_limit integer NOT NULL
        CHECK (purchased_visit_limit > 0),
    purchased_freeze_days_limit integer NOT NULL
        CHECK (purchased_freeze_days_limit >= 0),
    visits_left integer NOT NULL CHECK (visits_left >= 0),
    starts_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    status varchar(20) NOT NULL DEFAULT 'active'
        CHECK (
            status IN (
                'active',
                'frozen',
                'exhausted',
                'expired',
                'cancelled'
            )
        ),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_memberships_id_user UNIQUE (id, user_id),
    CONSTRAINT ck_memberships_time
        CHECK (expires_at > starts_at),
    CONSTRAINT ck_memberships_visits_limit
        CHECK (visits_left <= purchased_visit_limit)
);

CREATE UNIQUE INDEX ux_memberships_one_live_per_user
    ON memberships(user_id)
    WHERE status IN ('active', 'frozen');

CREATE TABLE membership_freezes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    membership_id uuid NOT NULL
        REFERENCES memberships(id) ON DELETE RESTRICT,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL,
    days_count integer NOT NULL CHECK (days_count > 0),
    created_at timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT ck_freeze_period
        CHECK (ends_at > starts_at),

    CONSTRAINT ck_freeze_whole_days
        CHECK (
            ends_at = starts_at + days_count * interval '24 hours'
        ),

    CONSTRAINT ex_freeze_overlap
        EXCLUDE USING gist (
            membership_id WITH =,
            tstzrange(starts_at, ends_at, '[)') WITH &&
        )
);

CREATE TABLE rooms (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name varchar(100) NOT NULL UNIQUE,
    capacity integer NOT NULL CHECK (capacity > 0),
    description text,
    is_active boolean NOT NULL DEFAULT true
);

CREATE TABLE class_types (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name varchar(100) NOT NULL UNIQUE,
    description text,
    default_duration_minutes integer NOT NULL
        CHECK (default_duration_minutes > 0),
    is_active boolean NOT NULL DEFAULT true
);

CREATE TABLE trainer_specializations (
    trainer_id uuid NOT NULL
        REFERENCES trainers(user_id) ON DELETE RESTRICT,
    class_type_id bigint NOT NULL
        REFERENCES class_types(id) ON DELETE RESTRICT,
    PRIMARY KEY (trainer_id, class_type_id)
);

CREATE TABLE class_sessions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    class_type_id bigint NOT NULL
        REFERENCES class_types(id) ON DELETE RESTRICT,
    trainer_id uuid NOT NULL
        REFERENCES trainers(user_id) ON DELETE RESTRICT,
    room_id bigint NOT NULL
        REFERENCES rooms(id) ON DELETE RESTRICT,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL,
    capacity integer NOT NULL CHECK (capacity > 0),
    status varchar(20) NOT NULL DEFAULT 'scheduled'
        CHECK (
            status IN (
                'scheduled',
                'completed',
                'cancelled'
            )
        ),
    created_at timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT ck_session_period
        CHECK (ends_at > starts_at),

    CONSTRAINT fk_session_trainer_specialization
        FOREIGN KEY (trainer_id, class_type_id)
        REFERENCES trainer_specializations(
            trainer_id,
            class_type_id
        ) ON DELETE RESTRICT,

    CONSTRAINT ex_trainer_session_overlap
        EXCLUDE USING gist (
            trainer_id WITH =,
            tstzrange(starts_at, ends_at, '[)') WITH &&
        )
        WHERE (status <> 'cancelled'),

    CONSTRAINT ex_room_session_overlap
        EXCLUDE USING gist (
            room_id WITH =,
            tstzrange(starts_at, ends_at, '[)') WITH &&
        )
        WHERE (status <> 'cancelled')
);

CREATE TABLE class_bookings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id uuid NOT NULL
        REFERENCES class_sessions(id) ON DELETE RESTRICT,
    user_id uuid NOT NULL
        REFERENCES users(id) ON DELETE RESTRICT,
    membership_id uuid NOT NULL,
    status varchar(24) NOT NULL DEFAULT 'booked'
        CHECK (
            status IN (
                'booked',
                'attended',
                'no_show',
                'cancelled',
                'cancelled_by_club'
            )
        ),
    booked_at timestamptz NOT NULL DEFAULT now(),
    cancelled_at timestamptz,

    CONSTRAINT fk_booking_owned_membership
        FOREIGN KEY (membership_id, user_id)
        REFERENCES memberships(id, user_id)
        ON DELETE RESTRICT,

    CONSTRAINT uq_booking_id_membership
        UNIQUE (id, membership_id),

    CONSTRAINT ck_booking_cancel_time
        CHECK (
            (
                status IN ('cancelled', 'cancelled_by_club')
                AND cancelled_at IS NOT NULL
            )
            OR
            (
                status NOT IN ('cancelled', 'cancelled_by_club')
                AND cancelled_at IS NULL
            )
        )
);

CREATE UNIQUE INDEX ux_active_booking_per_user_session
    ON class_bookings(session_id, user_id)
    WHERE status IN ('booked', 'attended', 'no_show');

CREATE TABLE visits (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    booking_id uuid NOT NULL UNIQUE
        REFERENCES class_bookings(id) ON DELETE RESTRICT,
    checked_in_at timestamptz NOT NULL DEFAULT now(),
    checked_in_by uuid NOT NULL
        REFERENCES users(id) ON DELETE RESTRICT
);

CREATE TABLE membership_usage (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    membership_id uuid NOT NULL
        REFERENCES memberships(id) ON DELETE RESTRICT,
    booking_id uuid NOT NULL
        REFERENCES class_bookings(id) ON DELETE RESTRICT,
    delta smallint NOT NULL CHECK (delta IN (-1, 1)),
    reason varchar(30) NOT NULL
        CHECK (
            reason IN (
                'check_in',
                'no_show',
                'admin_correction'
            )
        ),
    compensates_usage_id uuid UNIQUE
        REFERENCES membership_usage(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT ck_usage_reason_delta
        CHECK (
            (
                reason IN ('check_in', 'no_show')
                AND delta = -1
                AND compensates_usage_id IS NULL
            )
            OR
            (
                reason = 'admin_correction'
                AND delta = 1
                AND compensates_usage_id IS NOT NULL
            )
        ),

    CONSTRAINT fk_usage_booking_membership
        FOREIGN KEY (booking_id, membership_id)
        REFERENCES class_bookings(id, membership_id)
        ON DELETE RESTRICT,

    CONSTRAINT uq_usage_booking_reason
        UNIQUE (booking_id, reason)
);

CREATE UNIQUE INDEX ux_usage_one_debit_per_booking
    ON membership_usage(booking_id)
    WHERE delta = -1;

CREATE TABLE payments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    membership_id uuid NOT NULL
        REFERENCES memberships(id) ON DELETE RESTRICT,
    operation varchar(20) NOT NULL
        CHECK (operation IN ('purchase', 'refund')),
    amount numeric(12,2) NOT NULL
        CHECK (amount > 0),
    method varchar(20) NOT NULL
        CHECK (method IN ('cash', 'card')),
    status varchar(20) NOT NULL
        CHECK (status IN ('succeeded', 'failed')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX ux_successful_purchase_per_membership
    ON payments(membership_id)
    WHERE operation = 'purchase'
      AND status = 'succeeded';

CREATE UNIQUE INDEX ux_successful_refund_per_membership
    ON payments(membership_id)
    WHERE operation = 'refund'
      AND status = 'succeeded';

CREATE TABLE plan_price_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    plan_id bigint NOT NULL
        REFERENCES membership_plans(id) ON DELETE RESTRICT,
    old_price numeric(12,2) NOT NULL
        CHECK (old_price > 0),
    new_price numeric(12,2) NOT NULL
        CHECK (new_price > 0),
    changed_by uuid
        REFERENCES users(id) ON DELETE SET NULL,
    changed_at timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT ck_price_really_changed
        CHECK (old_price <> new_price)
);

CREATE TABLE audit_logs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    table_name varchar(100) NOT NULL,
    record_id text NOT NULL,
    operation varchar(10) NOT NULL
        CHECK (operation IN ('INSERT', 'UPDATE', 'DELETE')),
    old_data jsonb,
    new_data jsonb,
    changed_by uuid
        REFERENCES users(id) ON DELETE SET NULL,
    changed_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX ix_memberships_user_history
    ON memberships(user_id, starts_at DESC);

CREATE INDEX ix_freezes_membership_time
    ON membership_freezes(membership_id, starts_at);

CREATE INDEX ix_sessions_start_status
    ON class_sessions(starts_at, status);

CREATE INDEX ix_bookings_session_status
    ON class_bookings(session_id, status);

CREATE INDEX ix_bookings_membership_status
    ON class_bookings(membership_id, status);

CREATE INDEX ix_usage_membership_time
    ON membership_usage(membership_id, created_at);

CREATE INDEX ix_payments_created_status
    ON payments(created_at, status);

CREATE INDEX ix_audit_table_record_time
    ON audit_logs(table_name, record_id, changed_at DESC);

-- Служебная таблица времени обновления месячного отчёта.
CREATE TABLE c_analytics_snapshot_meta (
    singleton boolean PRIMARY KEY CHECK (singleton),
    refreshed_at timestamptz NOT NULL
);

-- Индексы аналитики, добавленные миграцией cb8e4a126f06.
CREATE INDEX ix_c_analytics_membership_expires ON memberships(expires_at);
CREATE INDEX ix_c_analytics_booking_booked ON class_bookings(booked_at);
CREATE INDEX ix_c_analytics_booking_cancelled ON class_bookings(cancelled_at)
    WHERE status IN ('cancelled', 'cancelled_by_club');
CREATE INDEX ix_c_analytics_visit_checked_in ON visits(checked_in_at);
CREATE INDEX ix_c_analytics_usage_created ON membership_usage(created_at);

COMMIT;
