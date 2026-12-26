"""Ошибки бизнес-операций с профилями тренеров."""


class TrainerNotFoundError(Exception):
    pass


class TrainerAlreadyExistsError(Exception):
    pass


class InvalidTrainerAccountError(Exception):
    """У указанного пользователя нет роли тренера."""


class InactiveTrainerAccountError(Exception):
    """Неактивный пользователь не может стать доступным тренером."""
