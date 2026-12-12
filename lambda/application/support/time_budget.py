"""One monotonic time budget shared by preparation and transport."""
from contextlib import contextmanager
from contextvars import ContextVar
import time

from domain.errors import Retryable

_active_budget = ContextVar("gatcha_budget", default=None)


class TimeBudget:
    """配信準備と通信で共有する、単調増加時計に基づく時間予算。
    Lambdaの残り時間から状態保存用の余裕を確保し、処理期限を決める。
    有効化した範囲で予算を共有し、超過時は再試行可能な例外を送出する。"""
    def __init__(self, seconds=35, *, remaining_millis=None, clock=time.monotonic):
        available = seconds
        if remaining_millis is not None:
            available = min(available, max(0, remaining_millis() / 1000 - 10))
        self.clock = clock
        self.deadline = clock() + available

    def check(self):
        if self.clock() >= self.deadline:
            raise Retryable("preparation_budget")

    def timeout(self, maximum):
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


def bounded_timeout(maximum):
    budget = _active_budget.get()
    return budget.timeout(maximum) if budget is not None else maximum
