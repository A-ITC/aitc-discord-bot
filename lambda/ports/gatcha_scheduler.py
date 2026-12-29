"""自動投稿の起動判定に必要なタイマー取得の契約。"""

from collections.abc import Sequence
from typing import Protocol

from domain.entities.timer import Timer


class ActiveTimers(Protocol):
    """定時投稿の対象を判定するために有効なタイマーを取得する。"""

    def list_active(self) -> Sequence[Timer]:
        """有効な自動投稿タイマーを一覧で取得する。"""
        ...
