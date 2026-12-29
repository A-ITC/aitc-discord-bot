"""One monotonic time budget shared by preparation and transport."""

from __future__ import annotations
from typing import TYPE_CHECKING

from contextlib import contextmanager
from contextvars import ContextVar
import time

from domain.errors import Retryable

if TYPE_CHECKING:
    from collections.abc import Callable

_active_budget = ContextVar("gatcha_budget", default=None)


class TimeBudget:
    """配信準備と通信で共有する、単調増加時計に基づく時間予算。
    Lambdaの残り時間から状態保存用の余裕を確保し、処理期限を決める。
    有効化した範囲で予算を共有し、超過時は再試行可能な例外を送出する。"""

    def __init__(
        self,
        seconds: float = 35,
        *,
        remaining_millis: Callable[[], int] | None = None,
        reserve_seconds: float = 10,
        clock: Callable[[], float] = time.monotonic,
    ):
        """処理に必要な依存関係と設定を保持する。"""
        available = seconds
        if remaining_millis is not None:
            available = min(
                available, max(0, remaining_millis() / 1000 - reserve_seconds)
            )
        self.clock = clock
        self.deadline = clock() + available
        parent = _active_budget.get()
        if parent is not None:
            self.deadline = min(self.deadline, parent.deadline)

    def check(self):
        if self.clock() >= self.deadline:
            raise Retryable("preparation_budget")

    def timeout(self, maximum: float):
        """残り予算内で通信の待ち時間を求める。"""
        self.check()
        return min(maximum, self.deadline - self.clock())

    @contextmanager
    def activate(self):
        token = _active_budget.set(self)
        try:
            self.check()
            yield self
        finally:
            _active_budget.reset(token)


def bounded_timeout(maximum: float):
    """有効な時間予算を通信の待ち時間に反映する。"""
    budget = _active_budget.get()
    return budget.timeout(maximum) if budget is not None else maximum
