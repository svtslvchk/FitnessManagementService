class MembershipNotFoundError(Exception):
    pass


class ActiveMembershipAlreadyExistsError(Exception):
    pass


class MembershipAccessDeniedError(Exception):
    pass


class MembershipPurchaseUnavailableError(Exception):
    pass


class MembershipLifecycleConflictError(Exception):
    detail = "Membership operation conflicts with current state"


class MembershipNotActiveError(MembershipLifecycleConflictError):
    detail = "Membership is not active"


class MembershipFreezeLimitExceededError(MembershipLifecycleConflictError):
    detail = "Freeze days limit exceeded"


class MembershipFreezeBookingConflictError(MembershipLifecycleConflictError):
    detail = "A booked class starts during the freeze"


class MembershipRefundNotAllowedError(MembershipLifecycleConflictError):
    detail = "Membership cannot be refunded"


class MembershipAlreadyRefundedError(MembershipLifecycleConflictError):
    detail = "Membership already refunded"


class MembershipFreezePeriodError(MembershipLifecycleConflictError):
    detail = "Freeze period is out of range"


class MembershipLifecycleRetryError(Exception):
    pass
