"""Domain exceptions for rooms (HTTP details are handled by the router)."""


class RoomNotFoundError(Exception):
    pass


class RoomAlreadyExistsError(Exception):
    pass


class RoomCapacityConflictError(Exception):
    pass


class RoomInactiveError(Exception):
    """Reserved for the class scheduling module."""
    pass
