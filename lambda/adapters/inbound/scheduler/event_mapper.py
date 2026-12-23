"""Parse an hourly Scheduler event before entering the use case."""
from datetime import datetime
from domain.errors import InvalidCommand

def scheduled_timestamp(value: object):
    """予定時刻を日時へ変換し、タイムゾーン付きの毎正時であることを検証する。"""
    if not isinstance(value, str):
        raise InvalidCommand("Missing scheduled_time")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.minute or stamp.second or stamp.microsecond:
        raise InvalidCommand("Expected an hourly scheduled_time")
    return stamp
