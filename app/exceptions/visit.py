"""Attendance-specific errors mapped to HTTP by the B router."""


class VisitNotFoundError(Exception):
    """The booking or attendance record is missing."""


class VisitConflictError(Exception):
    """The proposed attendance transition violates business rules."""


class VisitAccessDeniedError(Exception):
    """The actor cannot manage this class's attendance."""


class VisitIntegrityError(Exception):
    """Recorded attendance and membership ledger do not agree."""


class VisitRetryError(Exception):
    """A concurrency conflict requires retry."""
