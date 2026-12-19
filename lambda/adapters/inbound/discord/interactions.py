import json

from adapters.inbound.discord.history import history_job
from adapters.config import Config
from adapters.inbound.discord.interaction_types import interaction_types
from adapters.shared.discord.application_command_type import ApplicationCommandType
from adapters.shared.discord.interaction_type import InteractionType
from adapters.inbound.discord.dependencies import InteractionDependencies
from adapters.inbound.http.responses import RequestError


def _unique_object(pairs):
    """JSONのキー重複を拒否し、キーと値の組から辞書を作る。"""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def _reject_constant(_):
    """JSON内のNaNやInfinityなどの非有限値を拒否する。"""
    raise ValueError("invalid_json_constant")


def parse_interaction(body: bytes) -> dict:
    """本文をJSONとして解析し、種別を変換したInteractionを返す。"""
    try:
        interaction = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object,
                                 parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise RequestError(400, "invalid_json") from None
    return _typed_interaction(interaction)


def _typed_interaction(interaction):
    """種別を変換し、形式不正や過剰な入れ子をHTTP 400のエラーへ変換する。"""
    try:
        return interaction_types(interaction)
    except ValueError as error:
        raise RequestError(400, str(error)) from None
    except RecursionError:
        raise RequestError(400, "invalid_options") from None


def dispatch(interaction: dict, config: Config, dependencies: InteractionDependencies) -> dict | None:
    """接続確認PINGに応答し、コマンドは実行元を検証して受付処理へ渡す。"""
    if not isinstance(interaction.get("type"), InteractionType):
        interaction = _typed_interaction(interaction)
    kind = interaction["type"]
    if kind == InteractionType.PING:
        return {"type": 1}
    if kind not in (InteractionType.APPLICATION_COMMAND, InteractionType.MODAL_SUBMIT):
        raise RequestError(400, "unsupported_interaction")
    if kind == InteractionType.MODAL_SUBMIT:
        modal_data = interaction.get("data")
        if (not isinstance(modal_data, dict) or not isinstance(modal_data.get("custom_id"), str)
                or not modal_data["custom_id"].startswith("mail:")):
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
    if not isinstance(data, dict):
        raise RequestError(400, "invalid_command")
    if kind == InteractionType.MODAL_SUBMIT or data.get("name") == "mail":
        if ((kind == InteractionType.MODAL_SUBMIT and dependencies.send_mail is None)
                or (kind == InteractionType.APPLICATION_COMMAND and dependencies.mail_command is None)):
            raise RequestError(400, "unsupported_interaction")
        from adapters.inbound.discord.mail import accept_mail
        return accept_mail(interaction, dependencies)
    if (data["type"] not in (ApplicationCommandType.CHAT_INPUT, ApplicationCommandType.USER, ApplicationCommandType.MESSAGE)
            or not isinstance(data.get("name"), str)
            or not data["name"] or len(data["name"]) > 32):
        raise RequestError(400, "invalid_command")
    from adapters.inbound.discord.intake import accept
    job = history_job(interaction)
    return accept(interaction, config, job, dependencies.intake)
