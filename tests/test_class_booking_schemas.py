"""Schema validation and serialization for class bookings."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.class_booking import (
    ClassBookingCreateSchema, ClassBookingListSchema, ClassBookingReadSchema,
)


def test_create_has_only_session_id():
    session_id = uuid4()
    item = ClassBookingCreateSchema(session_id=str(session_id))
    assert item.session_id == session_id
    assert item.model_dump() == {"session_id": session_id}


@pytest.mark.parametrize("data", [
    {}, {"session_id": "invalid"}, {"session_id": None},
    {"session_id": str(uuid4()), "membership_id": str(uuid4())},
    {"session_id": str(uuid4()), "user_id": str(uuid4())},
])
def test_create_rejects_bad_data(data):
    with pytest.raises(ValidationError):
        ClassBookingCreateSchema.model_validate(data)


def test_read_and_page_are_typed():
    fields = dict(
        id=uuid4(), session_id=uuid4(), user_id=uuid4(), membership_id=uuid4(),
        status="booked", booked_at=datetime.now(timezone.utc), cancelled_at=None,
    )
    row = ClassBookingReadSchema.model_validate(fields)
    page = ClassBookingListSchema(items=[row], total=1, limit=20, offset=0)
    assert page.items[0].status == "booked"
    with pytest.raises(ValidationError):
        ClassBookingReadSchema.model_validate({**fields, "status": "paid"})
