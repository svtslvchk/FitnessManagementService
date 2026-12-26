"""Предметные исключения при создании, отмене и получении бронирований."""


class BookingNotFoundError(Exception):
    pass


class BookingConflictError(Exception):
    pass


class BookingRetryError(BookingConflictError):
    """При конкурентном изменении бронирований операцию необходимо безопасно повторить."""
