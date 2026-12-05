"""Validation tests for the class type catalogue."""

import pytest
from pydantic import ValidationError

from app.schemas.class_type import (
    ClassTypeCreateSchema, ClassTypeStatusSchema, ClassTypeUpdateSchema,
)


def test_create_class_type_trims_name():
    data = ClassTypeCreateSchema(name="  Pilates  ", default_duration_minutes=50)
    assert data.name == "Pilates"
    assert data.description is None


@pytest.mark.parametrize("data", [
    {"name": " ", "default_duration_minutes": 60},
    {"name": "X" * 101, "default_duration_minutes": 60},
    {"name": "Yoga\x00", "default_duration_minutes": 60},
    {"name": "Yoga", "default_duration_minutes": 0},
    {"name": "Yoga", "default_duration_minutes": -5},
    {"name": "Yoga", "default_duration_minutes": True},
    {"name": "Yoga", "default_duration_minutes": 2_147_483_648},
    {"name": "Yoga", "default_duration_minutes": 60, "is_active": False},
    {"name": "Yoga", "default_duration_minutes": 60, "description": "Bad\x00value"},
])
def test_invalid_class_type_create_is_rejected(data):
    with pytest.raises(ValidationError):
        ClassTypeCreateSchema(**data)


def test_patch_distinguishes_omitted_description_from_explicit_null():
    assert ClassTypeUpdateSchema().model_dump(exclude_unset=True) == {}
    assert ClassTypeUpdateSchema(description=None).model_dump(exclude_unset=True) == {
        "description": None,
    }


@pytest.mark.parametrize("data", [
    {"name": None},
    {"default_duration_minutes": None},
    {"default_duration_minutes": 0},
    {"is_active": False},
])
def test_patch_rejects_forbidden_fields_and_nulls(data):
    with pytest.raises(ValidationError):
        ClassTypeUpdateSchema(**data)


def test_status_requires_a_boolean():
    assert ClassTypeStatusSchema(is_active=False).is_active is False
    with pytest.raises(ValidationError):
        ClassTypeStatusSchema(is_active="false")
