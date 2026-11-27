class MembershipPlanNotFoundError(Exception):
    pass


class MembershipPlanAlreadyExistsError(Exception):
    pass


class MembershipPlanInactiveError(Exception):
    pass


class PlanPriceHistoryUnavailableError(Exception):
    pass
