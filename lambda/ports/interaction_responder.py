"""本人向けの初回応答・応答編集を行う契約。"""
from typing import Protocol

from application.dto.command_intake_dto import ReplyTarget


class InteractionResponder(Protocol):
    def acknowledge(self, target: ReplyTarget, payload: dict) -> bool: ...
    def reply(self, target: ReplyTarget, payload: dict, *, files=(), timeout: float = 5) -> dict: ...
