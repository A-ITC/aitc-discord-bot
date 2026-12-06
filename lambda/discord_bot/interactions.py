import json
import logging

from .commands.ping import execute
from .commands.history import history_job
from .config import Config
from .interaction_types import interaction_types
from .responses import RequestError, message
from .valueobjects.application_command_type import ApplicationCommandType
from .valueobjects.interaction_type import InteractionType
from .gatcha.ports import InteractionDependencies
from .gatcha.jobs import HistoryIdentity
from .gatcha.domain import interaction_token
from .gatcha.valueobjects.history_status import HistoryStatus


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


def dispatch(interaction: dict, config: Config, dependencies: InteractionDependencies) -> dict | None:
    if not isinstance(interaction.get("type"), InteractionType):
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
        return accept(interaction, config, job, dependencies.intake)
    identity = HistoryIdentity.from_job(job)
    if data["type"] == ApplicationCommandType.CHAT_INPUT and data["name"] == "ping":
        if "options" in data and data["options"] != []:
            history = dependencies.history()
            history.receive(identity)
            history.record_intake_failure(identity, retry=False, result="invalid_options")
            raise RequestError(400, "invalid_options")
        response, status, result = execute(), HistoryStatus.SUCCESS, "completed"
    else:
        response, status, result = message("このコマンドは現在利用できません。"), HistoryStatus.FAILED, "unsupported_command"
    # Initial response is independent of the latency and availability of the audit store.
    target = {"id": job["id"], "application_id": config.application_id,
              "token": interaction_token(interaction.get("token"))}
    dependencies.intake.responder.acknowledge(target, response)
    try:
        history = dependencies.history()
        history.receive(identity)
        history.update_pending(identity, status=status, result=result)
    except Exception as error:
        logging.getLogger("discord_bot").error("command audit job=%s exception_type=%s",
                                               identity.job_id, type(error).__name__)
    return None
