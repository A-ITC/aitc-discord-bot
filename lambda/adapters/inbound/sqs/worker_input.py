"""Select command and scheduled messages by kind at the SQS boundary."""
from application.dto.command_worker_dto import CommandWorkerInput
from adapters.inbound.discord.command_mapper import map_command
from .messages import decode_message
from .scheduled_message import decode_scheduled_message


def worker_input(value) -> CommandWorkerInput:
    """kindに応じてSQS本文を検証し、ワーカー入力DTOへ変換する。"""
    if not isinstance(value, dict):
        raise ValueError("Expected a worker message")
    if value.get("kind") == "command":
        job = decode_message(value)
        mapped = map_command(job["data"])
        return CommandWorkerInput(job, mapped.command, failure=mapped.failure,
                                  message_menu=mapped.message_menu, action=mapped.action)
    if value.get("kind") == "scheduled":
        return CommandWorkerInput(decode_scheduled_message(value))
    raise ValueError("Unsupported worker message")
