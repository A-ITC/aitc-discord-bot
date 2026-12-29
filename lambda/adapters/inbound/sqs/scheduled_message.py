"""Validate the Scheduler message selected by kind."""

from application.dto.command_execution_dto import ScheduledMessageBody
from application.messages.scheduled_message import ScheduledMessage


def decode_scheduled_message(value: object) -> ScheduledMessageBody:
    """自動投稿メッセージの属性・ID・時刻・操作名と設定世代を検証する。"""
    return ScheduledMessage.from_mapping(value).to_mapping()
