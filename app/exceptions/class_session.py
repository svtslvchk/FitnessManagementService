"""Domain exceptions for scheduling and managing group sessions."""


class ClassSessionNotFoundError(Exception):
    pass


class SessionInvalidScheduleError(Exception):
    """The interval is invalid, in the past, or can no longer be changed."""


class SessionUnavailableResourceError(Exception):
    """Room, trainer, user account, class type or specialization is unavailable."""


class SessionCapacityError(Exception):
    """Session capacity exceeds the selected room capacity."""


class SessionOverlapError(Exception):
    """The room or trainer already has a session at that time."""


class SessionHasBookingsError(Exception):
    """Changes require coordinated handling of already-created bookings."""


class SessionStatusConflictError(Exception):
    """A session's status cannot undergo the requested transition."""
