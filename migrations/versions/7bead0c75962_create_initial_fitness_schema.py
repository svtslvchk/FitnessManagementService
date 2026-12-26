"""Создание исходной схемы фитнес-клуба.

Ревизия: 7bead0c75962
Предыдущая ревизия: нет
Дата создания: 2026-11-18 16:55:52.687095
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '7bead0c75962'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Применение миграции."""
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.create_table('class_types',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('default_duration_minutes', sa.Integer(), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.CheckConstraint('default_duration_minutes > 0'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('membership_plans',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('duration_days', sa.Integer(), nullable=False),
    sa.Column('visit_limit', sa.Integer(), nullable=False),
    sa.Column('freeze_days_limit', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.CheckConstraint('duration_days > 0'),
    sa.CheckConstraint('freeze_days_limit >= 0'),
    sa.CheckConstraint('price > 0'),
    sa.CheckConstraint('visit_limit > 0'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('rooms',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('capacity', sa.Integer(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.CheckConstraint('capacity > 0'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('users',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('full_name', sa.String(length=200), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('password_hash', sa.Text(), nullable=False),
    sa.Column('role', sa.String(length=20), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("role IN ('client', 'trainer', 'admin')"),
    sa.CheckConstraint('email = lower(email)', name='ck_users_email_lowercase'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email')
    )
    op.create_table('audit_logs',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('table_name', sa.String(length=100), nullable=False),
    sa.Column('record_id', sa.Text(), nullable=False),
    sa.Column('operation', sa.String(length=10), nullable=False),
    sa.Column('old_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('new_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('changed_by', sa.UUID(), nullable=True),
    sa.Column('changed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("operation IN ('INSERT', 'UPDATE', 'DELETE')"),
    sa.ForeignKeyConstraint(['changed_by'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_audit_table_record_time', 'audit_logs', ['table_name', 'record_id', sa.literal_column('changed_at DESC')], unique=False)
    op.create_table('memberships',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('plan_id', sa.BigInteger(), nullable=False),
    sa.Column('purchased_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('purchased_duration_days', sa.Integer(), nullable=False),
    sa.Column('purchased_visit_limit', sa.Integer(), nullable=False),
    sa.Column('purchased_freeze_days_limit', sa.Integer(), nullable=False),
    sa.Column('visits_left', sa.Integer(), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status', sa.String(length=20), server_default=sa.text("'active'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('active', 'frozen', 'exhausted', 'expired', 'cancelled')"),
    sa.CheckConstraint('expires_at > starts_at', name='ck_memberships_time'),
    sa.CheckConstraint('purchased_duration_days > 0'),
    sa.CheckConstraint('purchased_freeze_days_limit >= 0'),
    sa.CheckConstraint('purchased_price > 0'),
    sa.CheckConstraint('purchased_visit_limit > 0'),
    sa.CheckConstraint('visits_left <= purchased_visit_limit', name='ck_memberships_visits_limit'),
    sa.CheckConstraint('visits_left >= 0'),
    sa.ForeignKeyConstraint(['plan_id'], ['membership_plans.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'user_id', name='uq_memberships_id_user')
    )
    op.create_index('ix_memberships_user_history', 'memberships', ['user_id', sa.literal_column('starts_at DESC')], unique=False)
    op.create_index('ux_memberships_one_live_per_user', 'memberships', ['user_id'], unique=True, postgresql_where=sa.text("status IN ('active', 'frozen')"))
    op.create_table('plan_price_history',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('plan_id', sa.BigInteger(), nullable=False),
    sa.Column('old_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('new_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('changed_by', sa.UUID(), nullable=True),
    sa.Column('changed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('new_price > 0'),
    sa.CheckConstraint('old_price <> new_price', name='ck_price_really_changed'),
    sa.CheckConstraint('old_price > 0'),
    sa.ForeignKeyConstraint(['changed_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['plan_id'], ['membership_plans.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('trainers',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('bio', sa.Text(), nullable=True),
    sa.Column('experience_years', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('is_available', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.CheckConstraint('experience_years >= 0'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('user_id')
    )
    op.create_table('membership_freezes',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('membership_id', sa.UUID(), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('days_count', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    postgresql.ExcludeConstraint((sa.column('membership_id'), '='), (sa.text("tstzrange(starts_at, ends_at, '[)')"), '&&'), using='gist', name='ex_freeze_overlap'),
    sa.CheckConstraint("ends_at = starts_at + days_count * interval '24 hours'", name='ck_freeze_whole_days'),
    sa.CheckConstraint('days_count > 0'),
    sa.CheckConstraint('ends_at > starts_at', name='ck_freeze_period'),
    sa.ForeignKeyConstraint(['membership_id'], ['memberships.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_freezes_membership_time', 'membership_freezes', ['membership_id', 'starts_at'], unique=False)
    op.create_table('payments',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('membership_id', sa.UUID(), nullable=False),
    sa.Column('operation', sa.String(length=20), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('method', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("method IN ('cash', 'card')"),
    sa.CheckConstraint("operation IN ('purchase', 'refund')"),
    sa.CheckConstraint("status IN ('succeeded', 'failed')"),
    sa.CheckConstraint('amount > 0'),
    sa.ForeignKeyConstraint(['membership_id'], ['memberships.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_payments_created_status', 'payments', ['created_at', 'status'], unique=False)
    op.create_index('ux_successful_purchase_per_membership', 'payments', ['membership_id'], unique=True, postgresql_where=sa.text("operation = 'purchase' AND status = 'succeeded'"))
    op.create_index('ux_successful_refund_per_membership', 'payments', ['membership_id'], unique=True, postgresql_where=sa.text("operation = 'refund' AND status = 'succeeded'"))
    op.create_table('trainer_specializations',
    sa.Column('trainer_id', sa.UUID(), nullable=False),
    sa.Column('class_type_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['class_type_id'], ['class_types.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['trainer_id'], ['trainers.user_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('trainer_id', 'class_type_id')
    )
    op.create_table('class_sessions',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('class_type_id', sa.BigInteger(), nullable=False),
    sa.Column('trainer_id', sa.UUID(), nullable=False),
    sa.Column('room_id', sa.BigInteger(), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('capacity', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), server_default=sa.text("'scheduled'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    postgresql.ExcludeConstraint((sa.column('room_id'), '='), (sa.text("tstzrange(starts_at, ends_at, '[)')"), '&&'), where=sa.text("status <> 'cancelled'"), using='gist', name='ex_room_session_overlap'),
    postgresql.ExcludeConstraint((sa.column('trainer_id'), '='), (sa.text("tstzrange(starts_at, ends_at, '[)')"), '&&'), where=sa.text("status <> 'cancelled'"), using='gist', name='ex_trainer_session_overlap'),
    sa.CheckConstraint("status IN ('scheduled', 'completed', 'cancelled')"),
    sa.CheckConstraint('capacity > 0'),
    sa.CheckConstraint('ends_at > starts_at', name='ck_session_period'),
    sa.ForeignKeyConstraint(['class_type_id'], ['class_types.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['room_id'], ['rooms.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['trainer_id', 'class_type_id'], ['trainer_specializations.trainer_id', 'trainer_specializations.class_type_id'], name='fk_session_trainer_specialization', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['trainer_id'], ['trainers.user_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_sessions_start_status', 'class_sessions', ['starts_at', 'status'], unique=False)
    op.create_table('class_bookings',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('session_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('membership_id', sa.UUID(), nullable=False),
    sa.Column('status', sa.String(length=24), server_default=sa.text("'booked'"), nullable=False),
    sa.Column('booked_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("(status IN ('cancelled', 'cancelled_by_club') AND cancelled_at IS NOT NULL) OR (status NOT IN ('cancelled', 'cancelled_by_club') AND cancelled_at IS NULL)", name='ck_booking_cancel_time'),
    sa.CheckConstraint("status IN ('booked', 'attended', 'no_show', 'cancelled', 'cancelled_by_club')"),
    sa.ForeignKeyConstraint(['membership_id', 'user_id'], ['memberships.id', 'memberships.user_id'], name='fk_booking_owned_membership', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['session_id'], ['class_sessions.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'membership_id', name='uq_booking_id_membership')
    )
    op.create_index('ix_bookings_membership_status', 'class_bookings', ['membership_id', 'status'], unique=False)
    op.create_index('ix_bookings_session_status', 'class_bookings', ['session_id', 'status'], unique=False)
    op.create_index('ux_active_booking_per_user_session', 'class_bookings', ['session_id', 'user_id'], unique=True, postgresql_where=sa.text("status IN ('booked', 'attended', 'no_show')"))
    op.create_table('membership_usage',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('membership_id', sa.UUID(), nullable=False),
    sa.Column('booking_id', sa.UUID(), nullable=False),
    sa.Column('delta', sa.SmallInteger(), nullable=False),
    sa.Column('reason', sa.String(length=30), nullable=False),
    sa.Column('compensates_usage_id', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(reason IN ('check_in', 'no_show') AND delta = -1 AND compensates_usage_id IS NULL) OR (reason = 'admin_correction' AND delta = 1 AND compensates_usage_id IS NOT NULL)", name='ck_usage_reason_delta'),
    sa.CheckConstraint("reason IN ('check_in', 'no_show', 'admin_correction')"),
    sa.CheckConstraint('delta IN (-1, 1)'),
    sa.ForeignKeyConstraint(['booking_id', 'membership_id'], ['class_bookings.id', 'class_bookings.membership_id'], name='fk_usage_booking_membership', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['booking_id'], ['class_bookings.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['compensates_usage_id'], ['membership_usage.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['membership_id'], ['memberships.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('booking_id', 'reason', name='uq_usage_booking_reason'),
    sa.UniqueConstraint('compensates_usage_id')
    )
    op.create_index('ix_usage_membership_time', 'membership_usage', ['membership_id', 'created_at'], unique=False)
    op.create_index('ux_usage_one_debit_per_booking', 'membership_usage', ['booking_id'], unique=True, postgresql_where=sa.text('delta = -1'))
    op.create_table('visits',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('booking_id', sa.UUID(), nullable=False),
    sa.Column('checked_in_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('checked_in_by', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['booking_id'], ['class_bookings.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['checked_in_by'], ['users.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('booking_id')
    )


def downgrade() -> None:
    """Откат миграции."""
    op.drop_table('visits')
    op.drop_index('ux_usage_one_debit_per_booking', table_name='membership_usage', postgresql_where=sa.text('delta = -1'))
    op.drop_index('ix_usage_membership_time', table_name='membership_usage')
    op.drop_table('membership_usage')
    op.drop_index('ux_active_booking_per_user_session', table_name='class_bookings', postgresql_where=sa.text("status IN ('booked', 'attended', 'no_show')"))
    op.drop_index('ix_bookings_session_status', table_name='class_bookings')
    op.drop_index('ix_bookings_membership_status', table_name='class_bookings')
    op.drop_table('class_bookings')
    op.drop_index('ix_sessions_start_status', table_name='class_sessions')
    op.drop_table('class_sessions')
    op.drop_table('trainer_specializations')
    op.drop_index('ux_successful_refund_per_membership', table_name='payments', postgresql_where=sa.text("operation = 'refund' AND status = 'succeeded'"))
    op.drop_index('ux_successful_purchase_per_membership', table_name='payments', postgresql_where=sa.text("operation = 'purchase' AND status = 'succeeded'"))
    op.drop_index('ix_payments_created_status', table_name='payments')
    op.drop_table('payments')
    op.drop_index('ix_freezes_membership_time', table_name='membership_freezes')
    op.drop_table('membership_freezes')
    op.drop_table('trainers')
    op.drop_table('plan_price_history')
    op.drop_index('ux_memberships_one_live_per_user', table_name='memberships', postgresql_where=sa.text("status IN ('active', 'frozen')"))
    op.drop_index('ix_memberships_user_history', table_name='memberships')
    op.drop_table('memberships')
    op.drop_index('ix_audit_table_record_time', table_name='audit_logs')
    op.drop_table('audit_logs')
    op.drop_table('users')
    op.drop_table('rooms')
    op.drop_table('membership_plans')
    op.drop_table('class_types')
