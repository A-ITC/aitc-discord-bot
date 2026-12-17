"""Failures shared by business rules, execution and external ports."""
from enum import StrEnum


class InvalidCommand(ValueError):
    """A controlled, user-facing explanation of an invalid operation."""

class UnsupportedCommand(InvalidCommand):
    pass

class Retryable(Exception):
    def __init__(self, reason="retryable", *, retry_after=None):
        super().__init__(reason)
        self.retry_after = retry_after

class UnknownDelivery(Exception):
    pass

class RejectionReason(StrEnum):
    AUTHENTICATION_FAILED = "authentication_failed"
    ACCESS_DENIED = "access_denied"
    NOT_FOUND = "not_found"
    INVALID_REQUEST = "invalid_request"
    REJECTED = "rejected"


class ExternalOperationRejected(Exception):
    """確実に拒否された外部操作。HTTPやプロバイダー固有コードは公開しない。"""
    def __init__(self, reason: RejectionReason = RejectionReason.REJECTED):
        self.reason = reason
        super().__init__(reason.value)

class TooLarge(Exception):
    pass

class WorkUnavailable(ExternalOperationRejected):
    def __init__(self, *, deleted=False, reason=RejectionReason.ACCESS_DENIED):
        self.deleted = deleted
        super().__init__(RejectionReason.NOT_FOUND if deleted else reason)
