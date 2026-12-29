"""Pure command validation, schedule parsing and random selection."""

from __future__ import annotations
from typing import TYPE_CHECKING

from datetime import datetime, timezone, timedelta
import random
from domain.errors import InvalidCommand
from domain.value_objects.schedule_slot import ScheduleSlot
from domain.value_objects.weekday import Weekday
from domain.entities.work import Work
from domain.value_objects.discord_id import DiscordId

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

JST = timezone(timedelta(hours=9))


def scheduled_slot(stamp: datetime) -> ScheduleSlot:
    """予定日時がタイムゾーン付きの正時かを確認し、JSTの投稿枠を返す。"""
    if (
        not isinstance(stamp, datetime)
        or stamp.utcoffset() is None
        or stamp.minute
        or stamp.second
        or stamp.microsecond
    ):
        raise InvalidCommand("Expected an hourly scheduled_time")

    # 予定日時のタイムゾーンで正時を確認してから、JSTの曜日と時刻に変換する。
    local = stamp.astimezone(JST)
    return ScheduleSlot(day=local.weekday(), hour=local.hour)


def schedule(day: str, hour: int) -> list[dict[str, int]]:
    """曜日と時刻を検証して投稿枠へ変換する。"""
    weekday = Weekday(day)
    if type(hour) is not int or not 0 <= hour <= 23:
        raise InvalidCommand("時刻は00:00〜23:00の選択肢から指定してください。")
    return [
        {
            "day": weekday.index,
            "hour": hour,
        }
    ]


def candidates(
    works: list[Work],
    channels: set[str],
    recent: list[str],
    skipped: Collection[str] = (),
) -> list[Work]:
    """無効な作品と除外対象を抽選候補から取り除く。"""
    live = [w for w in works if w.active and w.channel_id in channels]
    excluded = set(recent) if len(live) > 10 else set()
    return [
        w for w in live if w.message_id not in excluded and w.message_id not in skipped
    ]


def choose(values: Sequence[Work]) -> Work:
    """候補から作品を一つ選択する。"""
    return random.SystemRandom().choice(values)


def source_url(guild: str, channel: str, message: str) -> str:
    """元メッセージのURLを生成する。"""
    guild_id = DiscordId(guild)
    channel_id = DiscordId(channel)
    message_id = DiscordId(message)
    return f"https://discord.com/channels/{guild_id.value}/{channel_id.value}/{message_id.value}"
