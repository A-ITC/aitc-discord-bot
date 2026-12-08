"""Pure command validation, schedule parsing and random selection."""
from datetime import datetime, timezone, timedelta
import random
import re

from ..config import SNOWFLAKE
from .errors import InvalidCommand
from .valueobjects.weekday import Weekday
from .valueobjects.work import Work

ADMIN_ROLE_ID = "840827308251283456"
JST = timezone(timedelta(hours=9))


def snowflake(value):
    if not isinstance(value, str) or not SNOWFLAKE.fullmatch(value):
        raise InvalidCommand("IDは文字列のDiscord IDを指定してください。")
    return value


def interaction_token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,256}", value):
        raise InvalidCommand("Interaction Tokenが不正です。")
    return value


def schedule(day, hour):
    weekday = Weekday(day)
    if type(hour) is not int or not 0 <= hour <= 23:
        raise InvalidCommand("時刻は00:00〜23:00の選択肢から指定してください。")
    return [{"day": weekday.index, "hour": hour}]


def candidates(works: list[Work], channels: set[str], recent: list[str], skipped=()) -> list[Work]:
    live = [w for w in works if w.active and w.channel_id in channels]
    excluded = set(recent) if len(live) > 10 else set()
    return [w for w in live if w.message_id not in excluded and w.message_id not in skipped]


def choose(values):
    return random.SystemRandom().choice(values)


def source_url(guild, channel, message):
    return f"https://discord.com/channels/{snowflake(guild)}/{snowflake(channel)}/{snowflake(message)}"


def scheduled_timestamp(value):
    if not isinstance(value, str):
        raise InvalidCommand("Missing scheduled_time")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.minute or stamp.second or stamp.microsecond:
        raise InvalidCommand("Expected an hourly scheduled_time")
    return stamp
