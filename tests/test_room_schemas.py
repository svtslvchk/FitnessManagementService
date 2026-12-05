import pytest
from pydantic import ValidationError

from app.schemas.room import RoomCreateSchema, RoomUpdateSchema


def test_create_room_trims_name():
    data = RoomCreateSchema(name="  Boxing Hall  ", capacity=15)
    assert data.name == "Boxing Hall"
    assert data.description is None


@pytest.mark.parametrize("data", [
    {"name": " ", "capacity": 10},
    {"name": "A" * 101, "capacity": 10},
    {"name": "Test", "capacity": 0},
    {"name": "Test", "capacity": -1},
    {"name": "Test", "capacity": True},
    {"name": "Test", "capacity": 10, "is_active": False},
    {"name": "Test\x00", "capacity": 10},
])
def test_invalid_room_create_is_rejected(data):
    with pytest.raises(ValidationError):
        RoomCreateSchema(**data)


def test_patch_distinguishes_omitted_description_from_explicit_null():
    assert RoomUpdateSchema().model_dump(exclude_unset=True) == {}
    assert RoomUpdateSchema(description=None).model_dump(exclude_unset=True) == {
        "description": None,
    }


@pytest.mark.parametrize("data", [{"name": None}, {"capacity": None}, {"is_active": False}])
def test_patch_rejects_forbidden_fields_and_nulls(data):
    with pytest.raises(ValidationError):
        RoomUpdateSchema(**data)
