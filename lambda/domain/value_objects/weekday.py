"""ガチャのタイマー設定で選択する曜日を定義する。"""

from dataclasses import dataclass
from typing import ClassVar

from domain.errors import InvalidCommand


@dataclass(frozen=True, slots=True)
class Weekday:
    """投稿曜日の選択値を表す、検証済みで不変の値。
    MONからSUNだけを受け付け、月曜始まりの曜日番号へ変換する。
    不正な選択値は利用者へ案内可能なInvalidCommandとして拒否する。"""

    value: str

    # 定時実行で使うdatetime.weekday()の曜日番号に合わせて月曜から並べる。
    _VALUES: ClassVar[tuple[str, ...]] = (
        "MON",
        "TUE",
        "WED",
        "THU",
        "FRI",
        "SAT",
        "SUN",
    )

    def __post_init__(self):
        """タイマーの曜日が選択肢に含まれることを確認する。"""
        if not isinstance(self.value, str) or self.value not in self._VALUES:
            raise InvalidCommand("曜日は月曜〜日曜の選択肢から指定してください。")

    @property
    def index(self) -> int:
        """投稿枠に保存する曜日番号を月曜の0から日曜の6までの整数で返す。"""
        return self._VALUES.index(self.value)
