"""Domain exceptions for class types (HTTP details are handled by the router)."""


class ClassTypeNotFoundError(Exception):
    pass


class ClassTypeAlreadyExistsError(Exception):
    pass


class ClassTypeInactiveError(Exception):
    """Reserved for the class scheduling module."""
    pass
