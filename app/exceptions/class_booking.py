"""Domain exceptions for reserving, cancelling, and listing class bookings."""


class BookingNotFoundError(Exception):
    pass


class BookingConflictError(Exception):
    pass


class BookingRetryError(BookingConflictError):
    """Concurrent booking changes require the caller to retry safely."""
