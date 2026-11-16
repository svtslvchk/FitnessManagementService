import warnings

from sqlalchemy import BigInteger, ForeignKeyConstraint, Identity, Index, Numeric, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ExcludeConstraint, JSONB, UUID
from sqlalchemy.exc import SAWarning
from sqlalchemy.orm import configure_mappers
from sqlalchemy.schema import CreateIndex, CreateTable

from app.db.base import Base
from app.models import (
    AuditLog,
    ClassBooking,
    ClassSession,
    ClassType,
    Membership,
    MembershipFreeze,
    MembershipPlan,
    MembershipUsage,
    Payment,
    PlanPriceHistory,
    Room,
    Trainer,
    TrainerSpecialization,
    User,
    Visit,
)


EXPECTED_TABLES = {
    "audit_logs", "class_bookings", "class_sessions", "class_types",
    "membership_freezes", "membership_plans", "membership_usage", "memberships",
    "payments", "plan_price_history", "rooms", "trainer_specializations",
    "trainers", "users", "visits",
}

EXPECTED_COLUMNS = {
    "users": "id full_name email password_hash role is_active created_at",
    "trainers": "user_id bio experience_years is_available",
    "membership_plans": "id name description duration_days visit_limit freeze_days_limit price is_active",
    "memberships": "id user_id plan_id purchased_price purchased_duration_days purchased_visit_limit purchased_freeze_days_limit visits_left starts_at expires_at status created_at",
    "membership_freezes": "id membership_id starts_at ends_at days_count created_at",
    "rooms": "id name capacity description is_active",
    "class_types": "id name description default_duration_minutes is_active",
    "trainer_specializations": "trainer_id class_type_id",
    "class_sessions": "id class_type_id trainer_id room_id starts_at ends_at capacity status created_at",
    "class_bookings": "id session_id user_id membership_id status booked_at cancelled_at",
    "visits": "id booking_id checked_in_at checked_in_by",
    "membership_usage": "id membership_id booking_id delta reason compensates_usage_id created_at",
    "payments": "id membership_id operation amount method status created_at",
    "plan_price_history": "id plan_id old_price new_price changed_by changed_at",
    "audit_logs": "id table_name record_id operation old_data new_data changed_by changed_at",
}

EXPECTED_NULLABLE = {
    "trainers": "bio",
    "membership_plans": "description",
    "rooms": "description",
    "class_types": "description",
    "class_bookings": "cancelled_at",
    "membership_usage": "compensates_usage_id",
    "plan_price_history": "changed_by",
    "audit_logs": "old_data new_data changed_by",
}

EXPECTED_DEFAULTS = {
    "users": {"id": "gen_random_uuid()", "is_active": "true", "created_at": "now()"},
    "trainers": {"experience_years": "0", "is_available": "true"},
    "membership_plans": {"freeze_days_limit": "0", "is_active": "true"},
    "memberships": {"id": "gen_random_uuid()", "status": "'active'", "created_at": "now()"},
    "membership_freezes": {"id": "gen_random_uuid()", "created_at": "now()"},
    "rooms": {"is_active": "true"},
    "class_types": {"is_active": "true"},
    "class_sessions": {"id": "gen_random_uuid()", "status": "'scheduled'", "created_at": "now()"},
    "class_bookings": {"id": "gen_random_uuid()", "status": "'booked'", "booked_at": "now()"},
    "visits": {"id": "gen_random_uuid()", "checked_in_at": "now()"},
    "membership_usage": {"id": "gen_random_uuid()", "created_at": "now()"},
    "payments": {"id": "gen_random_uuid()", "created_at": "now()"},
    "plan_price_history": {"changed_at": "now()"},
    "audit_logs": {"changed_at": "now()"},
}


def test_all_models_registered_and_primary_keys():
    assert len((
        AuditLog, ClassBooking, ClassSession, ClassType, Membership,
        MembershipFreeze, MembershipPlan, MembershipUsage, Payment,
        PlanPriceHistory, Room, Trainer, TrainerSpecialization, User, Visit,
    )) == 15
    assert set(Base.metadata.tables) == EXPECTED_TABLES
    assert all(table.primary_key.columns for table in Base.metadata.tables.values())
    assert [column.name for column in Trainer.__table__.primary_key.columns] == ["user_id"]
    assert [column.name for column in TrainerSpecialization.__table__.primary_key.columns] == [
        "trainer_id", "class_type_id",
    ]


def test_columns_types_defaults_and_delete_actions():
    for table_name, names in EXPECTED_COLUMNS.items():
        table = Base.metadata.tables[table_name]
        assert list(table.columns.keys()) == names.split()
        nullable = set(EXPECTED_NULLABLE.get(table_name, "").split())
        defaults = EXPECTED_DEFAULTS.get(table_name, {})
        for column in table.columns:
            assert column.nullable == (column.name in nullable)
            server_default = column.server_default
            default_sql = (
                str(server_default.arg)
                if server_default is not None and not isinstance(server_default, Identity)
                else None
            )
            assert default_sql == defaults.get(column.name)
            if column.foreign_keys:
                assert all(foreign_key.ondelete in {"RESTRICT", "SET NULL"} for foreign_key in column.foreign_keys)

    for table_name in ("membership_plans", "rooms", "class_types", "plan_price_history", "audit_logs"):
        column = Base.metadata.tables[table_name].c.id
        assert isinstance(column.type, BigInteger)
        assert isinstance(column.identity, Identity) and column.identity.always

    for table_name in ("users", "memberships", "membership_freezes", "class_sessions", "class_bookings", "visits", "membership_usage", "payments"):
        column = Base.metadata.tables[table_name].c.id
        assert isinstance(column.type, UUID) and column.type.as_uuid
        assert str(column.server_default.arg) == "gen_random_uuid()"

    for table_name, names in {
        "membership_plans": "price",
        "memberships": "purchased_price",
        "payments": "amount",
        "plan_price_history": "old_price new_price",
    }.items():
        for name in names.split():
            numeric_type = Base.metadata.tables[table_name].c[name].type
            assert isinstance(numeric_type, Numeric)
            assert (numeric_type.precision, numeric_type.scale) == (12, 2)

    assert isinstance(AuditLog.__table__.c.old_data.type, JSONB)
    assert isinstance(AuditLog.__table__.c.new_data.type, JSONB)


def test_required_composite_foreign_keys():
    expected = {
        "class_sessions": ("fk_session_trainer_specialization", ("trainer_id", "class_type_id")),
        "class_bookings": ("fk_booking_owned_membership", ("membership_id", "user_id")),
        "membership_usage": ("fk_usage_booking_membership", ("booking_id", "membership_id")),
    }
    for table_name, (name, columns) in expected.items():
        constraints = Base.metadata.tables[table_name].constraints
        assert any(
            isinstance(constraint, ForeignKeyConstraint)
            and constraint.name == name
            and tuple(column.name for column in constraint.columns) == columns
            and constraint.ondelete == "RESTRICT"
            for constraint in constraints
        )

    assert any(
        isinstance(constraint, UniqueConstraint)
        and constraint.name == "uq_memberships_id_user"
        for constraint in Membership.__table__.constraints
    )


def test_special_indexes_and_exclusions_compile_for_postgresql():
    for table in Base.metadata.sorted_tables:
        assert "CREATE TABLE" in str(CreateTable(table).compile(dialect=postgresql.dialect()))

    partial_indexes = {
        "ux_memberships_one_live_per_user", "ux_active_booking_per_user_session",
        "ux_usage_one_debit_per_booking", "ux_successful_purchase_per_membership",
        "ux_successful_refund_per_membership",
    }
    ordinary_indexes = {
        "ix_memberships_user_history", "ix_freezes_membership_time",
        "ix_sessions_start_status", "ix_bookings_session_status",
        "ix_bookings_membership_status", "ix_usage_membership_time",
        "ix_payments_created_status", "ix_audit_table_record_time",
    }
    indexes = {
        index.name: index
        for table in Base.metadata.tables.values()
        for index in table.indexes
    }
    assert set(indexes) == partial_indexes | ordinary_indexes
    for index in indexes.values():
        assert "CREATE" in str(CreateIndex(index).compile(dialect=postgresql.dialect()))
    for name in partial_indexes:
        index = indexes[name]
        assert isinstance(index, Index) and index.unique
        assert index.dialect_options["postgresql"]["where"] is not None
        assert " WHERE " in str(CreateIndex(index).compile(dialect=postgresql.dialect()))

    exclusions = {
        constraint.name: constraint
        for table in Base.metadata.tables.values()
        for constraint in table.constraints
        if isinstance(constraint, ExcludeConstraint)
    }
    assert set(exclusions) == {
        "ex_freeze_overlap", "ex_trainer_session_overlap", "ex_room_session_overlap",
    }
    for constraint in exclusions.values():
        assert constraint.using == "gist"
        assert "EXCLUDE USING gist" in str(
            CreateTable(constraint.table).compile(dialect=postgresql.dialect())
        )


def test_mappers_configure_without_relationship_warnings():
    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        configure_mappers()
