from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.exceptions.payment import PaymentAccessDeniedError, PaymentNotFoundError
from app.services.payment_service import PaymentService
from tests.membership_cases import requires_database, seed_membership, seed_plan, seed_user


pytestmark = [requires_database, pytest.mark.asyncio]


async def test_payment_reads_filter_before_paginating_and_validate_ownership():
    before = datetime.now(UTC)
    owner, other = await seed_user(), await seed_user()
    plan = await seed_plan()
    _, older_payment = await seed_membership(owner, plan, status="cancelled", payment=True)
    membership, newer_payment = await seed_membership(owner, plan, payment=True)
    service = PaymentService(lambda: UnitOfWork(session_factory))

    page = await service.get_user_payments(
        owner, operation="purchase", status="succeeded",
        created_from=before, created_to=datetime.now(UTC), limit=1, offset=1,
    )
    assert page.total == 2 and page.items[0].id == older_payment
    assert (await service.get_user_payments(owner, operation="refund")).total == 0
    assert (await service.get_user_payments(owner, created_to=before - timedelta(days=1))).total == 0
    assert (await service.get_user_payments(other)).total == 0

    with pytest.raises(PaymentAccessDeniedError):
        await service.get_payment(newer_payment, user_id=other)
    with pytest.raises(PaymentNotFoundError):
        await service.get_payment(uuid4(), user_id=owner)
    read = await service.get_payment(newer_payment, user_id=other, is_admin=True)
    assert read.membership_id == membership and read.status == "succeeded"
    async with UnitOfWork(session_factory) as uow:
        assert (await uow.payments.get_successful_purchase(membership)).id == newer_payment
        assert len(await uow.payments.get_by_membership_id(membership)) == 1
