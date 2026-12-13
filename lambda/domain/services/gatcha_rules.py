"""Pure command validation, schedule parsing and random selection."""
from datetime import datetime, timezone, timedelta
import random
from domain.errors import InvalidCommand
from domain.value_objects.weekday import Weekday
from domain.entities.work import Work
from ports.identifier_validator import IdentifierValidator

ADMIN_ROLE_ID = "840827308251283456"
JST = timezone(timedelta(hours=9))


def schedule(day, hour):
    weekday = Weekday(day)
    if type(hour) is not int or not 0 <= hour <= 23:
        raise InvalidCommand("時刻は00:00〜23:00の選択肢から指定してください。")
    return [{
        "day": weekday.index,
        "hour": hour,
    }]


def candidates(works: list[Work], channels: set[str], recent: list[str], skipped=()) -> list[Work]:
    live = [w for w in works if w.active and w.channel_id in channels]
    excluded = set(recent) if len(live) > 10 else set()
    return [w for w in live if w.message_id not in excluded and w.message_id not in skipped]


def choose(values):
    return random.SystemRandom().choice(values)


def source_url(guild, channel, message, identifiers: IdentifierValidator):
    return f"https://discord.com/channels/{identifiers.validate(guild)}/{identifiers.validate(channel)}/{identifiers.validate(message)}"
