"""スケジューラーユースケースの入力日時と投入結果。"""
from dataclasses import dataclass
from datetime import datetime
from typing import Literal


@dataclass(frozen=True, slots=True)
class GatchaSchedulerInput:
    """外部イベントの文字列を解析済みの、タイムゾーン付き毎正時。"""

    scheduled_at: datetime

    def __post_init__(self):
        value = self.scheduled_at
        if (not isinstance(value, datetime) or value.utcoffset() is None
                or value.minute or value.second or value.microsecond):
            raise ValueError("scheduled_at must be a timezone-aware hourly datetime")


@dataclass(frozen=True, slots=True)
class GatchaSchedulerOutput:
    queued: int
    result: Literal["queued", "outside_window"] = "queued"
