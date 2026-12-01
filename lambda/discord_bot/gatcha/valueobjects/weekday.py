"""Validated, immutable weekday values for gatcha schedules."""
from dataclasses import dataclass
from typing import ClassVar

from ..errors import InvalidCommand


@dataclass(frozen=True, slots=True)
class Weekday:
    value: str

    _VALUES: ClassVar[tuple[str, ...]] = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")

    def __post_init__(self):
        if not isinstance(self.value, str) or self.value not in self._VALUES:
            raise InvalidCommand("曜日は月曜〜日曜の選択肢から指定してください。")

    @property
    def index(self) -> int:
        """Return the schedule's Monday-based weekday number (0 through 6)."""
        return self._VALUES.index(self.value)
