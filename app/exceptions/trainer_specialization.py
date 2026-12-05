"""Domain exceptions for trainer specialization management."""


class TrainerSpecializationAlreadyExistsError(Exception):
    """The trainer already holds this specialization."""


class TrainerSpecializationNotFoundError(Exception):
    """No link exists for the selected trainer and class type."""


class TrainerSpecializationInUseError(Exception):
    """A session references this specialization; removing it would break history."""


class InactiveClassTypeError(Exception):
    """Cannot assign an inactive class type to a trainer."""
