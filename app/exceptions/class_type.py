"""Предметные исключения для видов занятий; HTTP-ответы формируются в маршрутизаторе."""


class ClassTypeNotFoundError(Exception):
    pass


class ClassTypeAlreadyExistsError(Exception):
    pass


class ClassTypeInactiveError(Exception):
    """Исключение предусмотрено для модуля расписания."""
    pass
