from uuid import UUID


class MembershipUsageNotFoundError(Exception):
    pass


class MembershipUsageBookingNotFoundError(Exception):
    pass


class MembershipUsageConflictError(Exception):
    pass


class MembershipUsageIntegrityError(Exception):
    pass


class MembershipVisitBalanceIntegrityError(MembershipUsageIntegrityError):
    def __init__(self, membership_id: UUID, visits_left: int, reserved_visits: int) -> None:
        self.membership_id = membership_id
        self.visits_left = visits_left
        self.reserved_visits = reserved_visits
        super().__init__(
            f"Membership {membership_id} has {reserved_visits} reserved visits "
            f"and only {visits_left} visits left"
        )


class VisitWriteOffNotAllowedError(MembershipUsageConflictError):
    pass


class InsufficientVisitsError(MembershipUsageConflictError):
    pass


class VisitCompensationNotAllowedError(MembershipUsageConflictError):
    detail = "Only a visit debit can be compensated"


class MembershipVisitCreditNotAllowedError(VisitCompensationNotAllowedError):
    detail = "Membership cannot accept a visit credit"


class MembershipReactivationConflictError(MembershipUsageConflictError):
    detail = "A live membership already exists"
