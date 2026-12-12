"""自動投稿の起動判定に必要なタイマー取得の契約。"""
from collections.abc import Sequence
from typing import Protocol

from domain.entities.timer import Timer


class ActiveTimers(Protocol):
    def list_active(self) -> Sequence[Timer]: ...
