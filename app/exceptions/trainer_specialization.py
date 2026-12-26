"""Предметные исключения при управлении специализациями тренеров."""


class TrainerSpecializationAlreadyExistsError(Exception):
    """У тренера уже есть эта специализация."""


class TrainerSpecializationNotFoundError(Exception):
    """Связь между выбранным тренером и видом занятия отсутствует."""


class TrainerSpecializationInUseError(Exception):
    """На специализацию ссылается занятие; удаление нарушит сохранность истории."""


class InactiveClassTypeError(Exception):
    """Нельзя назначить тренеру неактивный вид занятия."""
