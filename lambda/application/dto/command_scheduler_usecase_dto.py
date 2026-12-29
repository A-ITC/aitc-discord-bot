"""CommandSchedulerUseCaseの入力日時と投入結果を定義する。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal


@dataclass(frozen=True, slots=True)
class CommandSchedulerUseCaseInput:
    """外部イベントから解析した予定日時を保持する。"""

    scheduled_at: datetime


@dataclass(frozen=True, slots=True)
class CommandSchedulerUseCaseOutput:
    """投入したジョブの件数と実行窓の判定結果。"""

    queued: int
    result: Literal["queued", "outside_window"] = "queued"
