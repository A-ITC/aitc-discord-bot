"""Schedulerイベントの日時文字列を解析する。"""

from datetime import datetime
from domain.errors import InvalidCommand


def scheduled_timestamp(value: object) -> datetime:
    """予定時刻の文字列を日時へ変換する。"""
    if not isinstance(value, str):
        raise InvalidCommand("Missing scheduled_time")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
