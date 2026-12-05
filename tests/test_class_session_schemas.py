"""Validation tests that do not require a database."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.class_session import ClassSessionCreateSchema, ClassSessionUpdateSchema

START = datetime(2032, 1, 15, 11, 0, tzinfo=timezone.utc)


def valid(**overrides):
    fields = dict(class_type_id=1, trainer_id=uuid4(), room_id=1, starts_at=START, capacity=20)
    fields.update(overrides)
    return fields


def test_create_default_end_time_and_timezone():
    result = ClassSessionCreateSchema(**valid())
    assert result.ends_at is None
    assert result.starts_at.utcoffset() == timedelta(0)


def test_create_with_explicit_end():
    result = ClassSessionCreateSchema(**valid(ends_at=START + timedelta(minutes=45)))
    assert result.ends_at > result.starts_at


@pytest.mark.parametrize("override", [
    {"capacity": 0}, {"capacity": -1}, {"capacity": True},
    {"capacity": 1.5}, {"capacity": "20"},
    {"class_type_id": 0}, {"room_id": -1},
    {"starts_at": datetime(2032, 1, 15, 11)},
    {"ends_at": datetime(2032, 1, 15, 13)},
    {"ends_at": START}, {"ends_at": START - timedelta(minutes=1)},
    {"trainer_id": "invalid"}, {"unexpected": "field"},
])
def test_create_rejects_bad_data(override):
    with pytest.raises(ValidationError):
        ClassSessionCreateSchema(**valid(**override))


@pytest.mark.parametrize("override", [
    {"starts_at": None}, {"ends_at": None}, {"capacity": None},
    {"room_id": None}, {"trainer_id": None}, {"class_type_id": None},
    {"capacity": 0}, {"capacity": "50"},
    {"starts_at": datetime(2032, 1, 15, 11)},
    {"ends_at": START, "starts_at": START + timedelta(minutes=1)},
    {"status": "completed"},
])
def test_update_rejects_invalid_fields(override):
    with pytest.raises(ValidationError):
        ClassSessionUpdateSchema(**override)


def test_partial_update_preserves_omitted_fields():
    data = ClassSessionUpdateSchema(capacity=25)
    assert data.model_dump(exclude_unset=True) == {"capacity": 25}


def test_update_rejects_explicit_null_but_allows_empty_patch():
    assert ClassSessionUpdateSchema().model_dump(exclude_unset=True) == {}
    with pytest.raises(ValidationError):
        ClassSessionUpdateSchema(room_id=None)
