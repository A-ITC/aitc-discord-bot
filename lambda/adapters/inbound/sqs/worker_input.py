"""Accept only versioned command and scheduled messages at the SQS boundary."""
from application.dto.command_worker_dto import CommandWorkerInput
from domain.errors import InvalidCommand
from adapters.inbound.discord.command_mapper import to_command
from .messages import decode_message
from .scheduled_message import decode_scheduled_message


def worker_input(value) -> CommandWorkerInput:
    if not isinstance(value, dict):
        raise ValueError("Expected a worker message")
    if value.get("kind") == "command":
        job = decode_message(value)
        try:
            command = to_command(job["data"])
        except InvalidCommand as error:
            return CommandWorkerInput(job, failure=error)
        return CommandWorkerInput(job, command, message_menu=job["data"]["type"] == 3)
    if value.get("kind") == "scheduled":
        return CommandWorkerInput(decode_scheduled_message(value))
    raise ValueError("Unsupported worker message")
