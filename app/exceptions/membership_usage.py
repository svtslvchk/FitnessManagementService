class MembershipUsageNotFoundError(Exception):
    pass


class MembershipUsageBookingNotFoundError(Exception):
    pass


class MembershipUsageConflictError(Exception):
    pass


class VisitWriteOffNotAllowedError(MembershipUsageConflictError):
    pass


class InsufficientVisitsError(MembershipUsageConflictError):
    pass


class VisitCompensationNotAllowedError(MembershipUsageConflictError):
    pass


class VisitAlreadyCompensatedError(MembershipUsageConflictError):
    pass


class MembershipReactivationConflictError(MembershipUsageConflictError):
    pass
