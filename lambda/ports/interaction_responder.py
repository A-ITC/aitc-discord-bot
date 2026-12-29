"""本人向けの初回応答・応答編集を行う契約。"""

from __future__ import annotations
from typing import TYPE_CHECKING

from typing import Protocol

from application.dto.command_request import ReplyTarget

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any


class InteractionResponder(Protocol):
    """Discordのインタラクションに初回応答を送り、元の応答を編集する。"""

    def acknowledge(self, target: ReplyTarget, payload: dict) -> bool:
        """初回応答を送信し、新たに応答した場合はTrue、応答済みの場合はFalseを返す。"""
        ...

    def reply(
        self,
        target: ReplyTarget,
        payload: dict,
        *,
        files: Sequence[dict[str, Any]] = (),
        timeout: float = 5,
    ) -> dict:
        """元の応答メッセージを指定した内容と添付ファイルで更新し、更新結果を返す。"""
        ...
