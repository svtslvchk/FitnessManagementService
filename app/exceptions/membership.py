class MembershipNotFoundError(Exception):
    pass


class ActiveMembershipAlreadyExistsError(Exception):
    pass


class MembershipAccessDeniedError(Exception):
    pass


class MembershipPurchaseUnavailableError(Exception):
    pass
