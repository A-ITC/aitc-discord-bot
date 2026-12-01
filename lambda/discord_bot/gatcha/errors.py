"""Exceptions shared by gatcha validation, delivery and persistence."""


class InvalidCommand(ValueError):
    pass


class Retryable(Exception):
    pass


class UnknownDelivery(Exception):
    """A write may have reached Discord; it must not be sent again."""


class TooLarge(Exception):
    pass
