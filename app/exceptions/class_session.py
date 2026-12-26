"""Предметные исключения при составлении расписания и управлении групповыми занятиями."""


class ClassSessionNotFoundError(Exception):
    pass


class SessionInvalidScheduleError(Exception):
    """Интервал некорректен, находится в прошлом или уже не может быть изменён."""


class SessionUnavailableResourceError(Exception):
    """Зал, тренер, учётная запись, вид занятия или специализация недоступны."""


class SessionCapacityError(Exception):
    """Вместимость занятия превышает вместимость выбранного зала."""


class SessionOverlapError(Exception):
    """Зал или тренер уже занят в этот интервал."""


class SessionHasBookingsError(Exception):
    """Изменения требуют согласованной обработки существующих бронирований."""


class SessionStatusConflictError(Exception):
    """Недопустимый переход статуса занятия."""
