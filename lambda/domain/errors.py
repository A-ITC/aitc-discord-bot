"""Failures shared by business rules, execution and external ports."""
class InvalidCommand(ValueError):
    """A controlled, user-facing explanation of an invalid operation."""

class UnsupportedCommand(InvalidCommand):
    pass

class Retryable(Exception):
    pass

class UnknownDelivery(Exception):
    pass

class ExternalOperationRejected(Exception):
    pass

class TooLarge(Exception):
    pass

class WorkUnavailable(Exception):
    def __init__(self, *, deleted=False):
        self.deleted = deleted
        super().__init__("source_work_unavailable")
