"""定時投稿のコマンド名と投稿種別を定義する。"""

from datetime import datetime, time
from enum import StrEnum

from domain.value_objects.schedule_slot import JST

SCHEDULED_POST = "scheduled_post"


class AnnouncementType(StrEnum):
    """月替わり12種類とAITCサーバー周年の投稿種別。"""

    JAN = "JAN"
    FEB = "FEB"
    MAR = "MAR"
    APR = "APR"
    MAY = "MAY"
    JUN = "JUN"
    JUL = "JUL"
    AUG = "AUG"
    SEP = "SEP"
    OCT = "OCT"
    NOV = "NOV"
    DEC = "DEC"
    ANNUAL = "ANNUAL"

    @property
    def category(self) -> str:
        """履歴で使用する投稿区分を返す。"""
        return "anniversary" if self is self.ANNUAL else "monthly"


class AnnouncementSchedule(StrEnum):
    """Schedulerの各設定から渡される投稿区分。"""

    MONTHLY = "monthly"
    ANNIVERSARY = "anniversary"

    def post_type(self, scheduled_at: datetime) -> AnnouncementType:
        """JSTの予定日を検証し、その日の投稿種別を返す。"""
        if scheduled_at.utcoffset() is None:
            raise ValueError("Expected a timezone-aware announcement schedule")
        local = scheduled_at.astimezone(JST)
        if local.time() == time.min:
            if self is self.MONTHLY and local.day == 1:
                return tuple(AnnouncementType)[local.month - 1]
            if self is self.ANNIVERSARY and (local.month, local.day) == (5, 9):
                return AnnouncementType.ANNUAL
        raise ValueError("Unexpected announcement schedule date or time")
