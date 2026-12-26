"""Предметные исключения для залов; HTTP-ответы формируются в маршрутизаторе."""


class RoomNotFoundError(Exception):
    pass


class RoomAlreadyExistsError(Exception):
    pass


class RoomCapacityConflictError(Exception):
    pass


class RoomInactiveError(Exception):
    """Исключение предусмотрено для модуля расписания."""
    pass
