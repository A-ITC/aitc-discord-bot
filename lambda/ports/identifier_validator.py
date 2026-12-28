"""Validate identifiers without binding business rules to a protocol format."""
from typing import Protocol


class IdentifierValidator(Protocol):
    """外部から受け取った識別子の形式を検証する。"""

    def validate(self, value: object) -> str:
        """識別子の形式を検証し、文字列として返す。"""
        ...
