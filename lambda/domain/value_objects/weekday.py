"""Validated, immutable weekday values for gatcha schedules."""
from dataclasses import dataclass
from typing import ClassVar

from domain.errors import InvalidCommand


@dataclass(frozen=True, slots=True)
class Weekday:
    """投稿曜日の選択値を表す、検証済みで不変の値。
    MONからSUNだけを受け付け、月曜始まりの曜日番号へ変換する。
    不正な選択値は利用者へ案内可能なInvalidCommandとして拒否する。"""
    value: str

    _VALUES: ClassVar[tuple[str, ...]] = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")

    def __post_init__(self):
        if not isinstance(self.value, str) or self.value not in self._VALUES:
            raise InvalidCommand("曜日は月曜〜日曜の選択肢から指定してください。")

    @property
    def index(self) -> int:
        """Return the schedule's Monday-based weekday number (0 through 6)."""
        return self._VALUES.index(self.value)
