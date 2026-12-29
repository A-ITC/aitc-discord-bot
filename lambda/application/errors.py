"""Failures exposed by application use cases."""

from domain.errors import (
    ExternalOperationRejected,
    InvalidCommand,
    Retryable,
    TooLarge,
    UnknownDelivery,
    UnsupportedCommand,
    WorkUnavailable,
)

__all__ = [
    "ExternalOperationRejected",
    "InvalidCommand",
    "Retryable",
    "TooLarge",
    "UnknownDelivery",
    "UnsupportedCommand",
    "WorkUnavailable",
]
