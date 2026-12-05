class UserNotFoundError(Exception):
    pass


class UserAlreadyExistsError(Exception):
    pass


class SelfDeactivationError(Exception):
    pass
