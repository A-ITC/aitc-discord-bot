"""Validate wire contracts and translate new/legacy commands before the use case."""
from application.dto.command_worker_dto import CommandWorkerInput
from domain.errors import InvalidCommand
from domain.value_objects.command import Command
from adapters.inbound.discord.command_mapper import to_command
from .messages import decode_message
from .jobs import decode_job


def worker_input(value) -> CommandWorkerInput:
    if isinstance(value, dict) and value.get("kind") != "scheduled" and ("kind" in value or "version" in value):
        job = decode_message(value)
        try:
            command = to_command(job["data"])
        except InvalidCommand as error:
            return CommandWorkerInput(job, failure=error)
        return CommandWorkerInput(job, command, message_menu=job["data"]["type"] == 3)
    job = decode_job(value)
    if job["action"]["sub_command"] == "auto":
        return CommandWorkerInput(job)
    options = dict(job.get("args", {}))
    if "slots" in options:
        slot = options.pop("slots")[0]
        options.update(day=("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")[slot["day"]], hour=slot["hour"])
    return CommandWorkerInput(job, Command("gatcha " + job["action"]["sub_command"], options), trusted_legacy=True)
