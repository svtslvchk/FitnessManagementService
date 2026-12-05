"""Request contracts for the trainer specializations API."""

import pytest
from pydantic import ValidationError

from app.schemas.trainer_specialization import TrainerSpecializationCreateSchema


def test_valid_class_type_id():
    obj = TrainerSpecializationCreateSchema(class_type_id=1)
    assert obj.class_type_id == 1
    assert TrainerSpecializationCreateSchema(class_type_id=2**63 - 1).class_type_id == 2**63 - 1


@pytest.mark.parametrize("data", [
    {},
    {"class_type_id": 0},
    {"class_type_id": -1},
    {"class_type_id": "1"},
    {"class_type_id": True},
    {"class_type_id": 1.5},
    {"class_type_id": None},
    {"class_type_id": 2**63},
    {"class_type_id": 1, "trainer_id": "not-allowed"},
    {"class_type_id": 1, "is_active": False},
])
def test_invalid_body_is_rejected(data):
    with pytest.raises(ValidationError):
        TrainerSpecializationCreateSchema.model_validate(data)
