"""CommandSchedulerUseCaseの入力日時と投入結果を定義する。"""
from dataclasses import dataclass
from datetime import datetime
from typing import Literal


@dataclass(frozen=True, slots=True)
class CommandSchedulerUseCaseInput:
    """外部イベントの文字列を解析済みの、タイムゾーン付き毎正時。"""

    scheduled_at: datetime

    def __post_init__(self):
        """予定日時がタイムゾーン付きの毎正時であることを検証する。"""
        value = self.scheduled_at
        if (not isinstance(value, datetime) or value.utcoffset() is None
                or value.minute or value.second or value.microsecond):
            raise ValueError("scheduled_at must be a timezone-aware hourly datetime")


@dataclass(frozen=True, slots=True)
class CommandSchedulerUseCaseOutput:
    """投入したジョブの件数と実行窓の判定結果。"""

    queued: int
    result: Literal["queued", "outside_window"] = "queued"
