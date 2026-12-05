"""Validation tests for the trainers API payloads."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.trainer import (
    TrainerAvailabilitySchema, TrainerCreateSchema, TrainerUpdateSchema,
)


def test_create_has_expected_defaults_and_trims_bio():
    user_id = uuid4()
    item = TrainerCreateSchema(user_id=str(user_id), bio="  Strength coach  ")
    assert item.user_id == user_id
    assert item.bio == "Strength coach"
    assert item.experience_years == 0


@pytest.mark.parametrize("invalid", [
    {"user_id": "invalid"},
    {"user_id": str(uuid4()), "experience_years": -1},
    {"user_id": str(uuid4()), "experience_years": True},
    {"user_id": str(uuid4()), "experience_years": 2.5},
    {"user_id": str(uuid4()), "experience_years": 2_147_483_648},
    {"user_id": str(uuid4()), "bio": "x" * 2001},
    {"user_id": str(uuid4()), "bio": "has\x00null"},
    {"user_id": str(uuid4()), "role": "admin"},
    {"user_id": str(uuid4()), "is_available": False},
])
def test_invalid_create_rejected(invalid):
    with pytest.raises(ValidationError):
        TrainerCreateSchema.model_validate(invalid)


def test_update_omitted_bio_differs_from_null():
    assert TrainerUpdateSchema().model_dump(exclude_unset=True) == {}
    assert TrainerUpdateSchema(bio=None).model_dump(exclude_unset=True) == {"bio": None}
    assert TrainerUpdateSchema(bio="  ").model_dump(exclude_unset=True) == {"bio": None}


@pytest.mark.parametrize("invalid", [
    {"experience_years": None},
    {"experience_years": -1},
    {"experience_years": "10"},
    {"experience_years": 10.5},
    {"user_id": str(uuid4())},
    {"is_available": True},
    {"bio": "bad\x00text"},
])
def test_invalid_update_rejected(invalid):
    with pytest.raises(ValidationError):
        TrainerUpdateSchema.model_validate(invalid)


@pytest.mark.parametrize("invalid", [None, "false", 0, 1, "true"])
def test_availability_requires_boolean(invalid):
    with pytest.raises(ValidationError):
        TrainerAvailabilitySchema(is_available=invalid)
    assert TrainerAvailabilitySchema(is_available=False).is_available is False
