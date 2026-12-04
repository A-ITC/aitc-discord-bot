"""Validated execution states shared by posting and management histories."""
from enum import Enum


class HistoryStatus(Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    RETRY = "RETRY"
    SENDING = "SENDING"
    DELIVERED = "DELIVERED"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    EXPIRED = "EXPIRED"
    SKIPPED = "SKIPPED"

    @property
    def is_terminal(self) -> bool:
        return self in {self.SUCCESS, self.FAILED, self.UNKNOWN, self.EXPIRED, self.SKIPPED}

    def __str__(self) -> str:
        return self.value
