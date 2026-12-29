"""Select command and scheduled messages by kind at the SQS boundary."""

from application.dto.command_execution_dto import CommandExecutionInput
from adapters.inbound.discord.command_input import command_input
from .messages import decode_message
from .scheduled_message import decode_scheduled_message


def worker_input(value: object) -> CommandExecutionInput:
    """kindに応じてSQS本文を検証し、ワーカー入力DTOへ変換する。"""
    if not isinstance(value, dict):
        raise ValueError("Expected a worker message")
    if value.get("kind") == "command":
        job = decode_message(value)
        return command_input(job)
    if value.get("kind") == "scheduled":
        return CommandExecutionInput(decode_scheduled_message(value))
    raise ValueError("Unsupported worker message")
