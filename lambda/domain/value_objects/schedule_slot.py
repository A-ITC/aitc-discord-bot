from dataclasses import dataclass
from datetime import timedelta, timezone

JST = timezone(timedelta(hours=9))


@dataclass(frozen=True, slots=True)
class ScheduleSlot:
    """週内の投稿曜日と時刻を表す不変の値。
    曜日は月曜始まりの0〜6、時刻は0〜23の整数として検証する。
    分を持たないJSTの投稿枠として、タイマーの照合に使用する。"""

    day: int
    hour: int

    def __post_init__(self):
        """投稿枠の曜日と時刻が整数で指定範囲内にあることを確認する。"""
        if type(self.day) is not int or not 0 <= self.day <= 6:
            raise ValueError("day must be an integer from 0 to 6")
        if type(self.hour) is not int or not 0 <= self.hour <= 23:
            raise ValueError("hour must be an integer from 0 to 23")
