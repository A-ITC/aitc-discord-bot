import json

from .commands.ping import execute
from .commands.history import history_job
from .config import Config
from .interaction_types import interaction_types
from .responses import RequestError, message
from .valueobjects.application_command_type import ApplicationCommandType
from .valueobjects.interaction_type import InteractionType


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("invalid_json_constant")


def parse_interaction(body: bytes) -> dict:
    try:
        interaction = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object,
                                 parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise RequestError(400, "invalid_json") from None
    return _typed_interaction(interaction)


def _typed_interaction(interaction):
    try:
        return interaction_types(interaction)
    except ValueError as error:
        raise RequestError(400, str(error)) from None
    except RecursionError:
        raise RequestError(400, "invalid_options") from None


def dispatch(interaction: dict, config: Config) -> dict | None:
    interaction = _typed_interaction(interaction)
    kind = interaction["type"]
    if kind == InteractionType.PING:
        return {"type": 1}
    if kind != InteractionType.APPLICATION_COMMAND:
        raise RequestError(400, "unsupported_interaction")
    application_id = interaction.get("application_id")
    guild_id = interaction.get("guild_id")
    if not isinstance(application_id, str) or not isinstance(guild_id, str):
        raise RequestError(403, "forbidden_context")
    if (application_id != config.application_id or guild_id not in config.guild_ids
            or not isinstance(interaction.get("member"), dict)
            or interaction.get("context", 0) != 0):
        raise RequestError(403, "forbidden_context")
    data = interaction.get("data")
    if (data["type"] not in (ApplicationCommandType.CHAT_INPUT, ApplicationCommandType.USER, ApplicationCommandType.MESSAGE)
            or not isinstance(data.get("name"), str)
            or not data["name"] or len(data["name"]) > 32):
        raise RequestError(400, "invalid_command")
    job = history_job(interaction)
    if ((data["type"] == ApplicationCommandType.CHAT_INPUT and data["name"] == "gatcha")
            or (data["type"] == ApplicationCommandType.MESSAGE and data["name"] in ("gatcha register", "gatcha remove"))):
        from .gatcha.intake import accept
        return accept(interaction, config, job)
    from .gatcha.runtime import aws
    from .gatcha.errors import InvalidCommand
    from .gatcha.valueobjects.history_status import HistoryStatus
    history = aws()[0].slash_commands_history
    history.receive(job)
    try:
        if data["type"] == ApplicationCommandType.CHAT_INPUT and data["name"] == "ping":
            if "options" in data and data["options"] != []:
                raise RequestError(400, "invalid_options")
            response = execute()
            history.update_pending(job, status=HistoryStatus.SUCCESS)
            return response
        history.update_pending(job, status=HistoryStatus.FAILED, result="unsupported_command")
        return message("このコマンドは現在利用できません。")
    except InvalidCommand as error:
        history.update_pending(job, status=HistoryStatus.FAILED, result="invalid_command")
        return message(str(error))
    except RequestError as error:
        history.update_pending(job, status=HistoryStatus.FAILED, result=error.reason)
        raise
    except Exception:
        # SQS may already have accepted a job; keep it eligible for execution/retry.
        history.update_pending(job, status=HistoryStatus.RETRY, result="intake_failure")
        raise
