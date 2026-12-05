"""Business failures of trainer profile operations."""


class TrainerNotFoundError(Exception):
    pass


class TrainerAlreadyExistsError(Exception):
    pass


class InvalidTrainerAccountError(Exception):
    """The referenced user does not have a trainer role."""


class InactiveTrainerAccountError(Exception):
    """An inactive user cannot become an available trainer."""
