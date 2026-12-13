"""Validate identifiers without binding business rules to a protocol format."""
from typing import Protocol


class IdentifierValidator(Protocol):
    def validate(self, value: object) -> str: ...
