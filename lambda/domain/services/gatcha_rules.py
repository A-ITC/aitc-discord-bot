"""Pure command validation, schedule parsing and random selection."""
from __future__ import annotations
from typing import TYPE_CHECKING

from datetime import datetime, timezone, timedelta
import random
from domain.errors import InvalidCommand
from domain.value_objects.weekday import Weekday
from domain.entities.work import Work
from ports.identifier_validator import IdentifierValidator

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

ADMIN_ROLE_ID = "840827308251283456"
JST = timezone(timedelta(hours=9))


def schedule(day: str, hour: int):
    """曜日と時刻を検証して投稿枠へ変換する。"""
    weekday = Weekday(day)
    if type(hour) is not int or not 0 <= hour <= 23:
        raise InvalidCommand("時刻は00:00〜23:00の選択肢から指定してください。")
    return [{
        "day": weekday.index,
        "hour": hour,
    }]


def candidates(works: list[Work], channels: set[str], recent: list[str], skipped: Collection[str] = ()) -> list[Work]:
    """無効な作品と除外対象を抽選候補から取り除く。"""
    live = [w for w in works if w.active and w.channel_id in channels]
    excluded = set(recent) if len(live) > 10 else set()
    return [w for w in live if w.message_id not in excluded and w.message_id not in skipped]


def choose(values: Sequence[Work]):
    """候補から作品を一つ選択する。"""
    return random.SystemRandom().choice(values)


def source_url(guild: str, channel: str, message: str, identifiers: IdentifierValidator):
    """元メッセージのURLを生成する。"""
    return f"https://discord.com/channels/{identifiers.validate(guild)}/{identifiers.validate(channel)}/{identifiers.validate(message)}"
