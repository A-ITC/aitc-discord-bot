"""本人向けの初回応答・応答編集を行う契約。"""
from __future__ import annotations
from typing import TYPE_CHECKING

from typing import Protocol

from application.dto.command_request import ReplyTarget

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any


class InteractionResponder(Protocol):
    def acknowledge(self, target: ReplyTarget, payload: dict) -> bool: ...
    def reply(self, target: ReplyTarget, payload: dict, *, files: Sequence[dict[str, Any]] = (), timeout: float = 5) -> dict: ...
