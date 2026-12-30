from dataclasses import asdict
from typing import Any

from application.messages.json_body import load_body

from adapters.inbound.discord.history import history_job
from adapters.config import Config
from adapters.inbound.discord.interaction_types import interaction_types
from domain.value_objects.application_command_type import ApplicationCommandType
from adapters.shared.discord.component_type import ComponentType
from adapters.shared.discord.interaction_type import InteractionType
from adapters.shared.discord.omikuji import OMIKUJI_REDRAW_ID
from adapters.inbound.discord.dependencies import InteractionDependencies
from adapters.inbound.http.responses import RequestError


def parse_interaction(body: bytes) -> dict:
    """本文をJSONとして解析し、種別を変換したInteractionを返す。"""
    # 1. UTF-8の本文を解析し、重複キー・非有限値・過剰な入れ子はHTTP 400にする。
    try:
        interaction = load_body(body.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise RequestError(400, "invalid_json") from None
    # 2. 解析済みの辞書に含まれる種別をEnumへ変換する。
    return _typed_interaction(interaction)


def _typed_interaction(interaction: object) -> dict[str, Any]:
    """種別を変換し、形式不正や過剰な入れ子をHTTP 400のエラーへ変換する。"""
    # 1. Interactionと引数の種別を変換し、変換失敗は境界の入力エラーとして返す。
    try:
        return interaction_types(interaction)
    except ValueError as error:
        raise RequestError(400, str(error)) from None
    except RecursionError:
        raise RequestError(400, "invalid_options") from None


def dispatch(
    interaction: dict, config: Config, dependencies: InteractionDependencies
) -> dict | None:
    """Interactionの種別と実行元を検証し、対応するUsecaseの入口へ渡す。"""
    # 1. 未変換の入力では種別をEnumへ変換し、振り分けに使うInteraction Typeを取得する。
    if not isinstance(interaction.get("type"), InteractionType):
        interaction = _typed_interaction(interaction)
    kind = interaction["type"]
    # 2. 接続確認PINGは専用Usecaseへ渡し、PONGを同期応答用の辞書として返す。
    if kind == InteractionType.PING:
        from application.dto.discord_ping_usecase_dto import DiscordPingUseCaseInput
        from application.usecases.discord_ping_usecase import DiscordPingUseCase

        return asdict(DiscordPingUseCase().execute(DiscordPingUseCaseInput()))
    # 3. 対応する種別と、ボタン・モーダルの識別子を確認する。
    if kind not in (
        InteractionType.APPLICATION_COMMAND,
        InteractionType.MESSAGE_COMPONENT,
        InteractionType.MODAL_SUBMIT,
    ):
        raise RequestError(400, "unsupported_interaction")
    data = interaction.get("data")
    if kind == InteractionType.MODAL_SUBMIT:
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("custom_id"), str)
            or not data["custom_id"].startswith("mail:")
        ):
            raise RequestError(400, "unsupported_interaction")
    elif kind == InteractionType.MESSAGE_COMPONENT and (
        not isinstance(data, dict)
        or data.get("custom_id") != OMIKUJI_REDRAW_ID
        or type(data.get("component_type")) is not int
        or data["component_type"] != ComponentType.BUTTON.value
    ):
        raise RequestError(400, "unsupported_interaction")
    # 4. Application ID・許可サーバー・実行者情報・実行コンテキストを照合する。
    application_id = interaction.get("application_id")
    guild_id = interaction.get("guild_id")
    if not isinstance(application_id, str) or not isinstance(guild_id, str):
        raise RequestError(403, "forbidden_context")
    if (
        application_id != config.application_id
        or guild_id not in config.guild_ids
        or not isinstance(interaction.get("member"), dict)
        or interaction.get("context", 0) != 0
    ):
        raise RequestError(403, "forbidden_context")
    # 5. おみくじのボタンは、押下時の返信先を保って通常コマンドへ変換する。
    if kind == InteractionType.MESSAGE_COMPONENT:
        data = {
            "type": ApplicationCommandType.CHAT_INPUT,
            "name": "omikuji",
        }
        interaction = {
            **interaction,
            "type": InteractionType.APPLICATION_COMMAND,
            "data": data,
        }
    elif not isinstance(data, dict):
        raise RequestError(400, "invalid_command")
    # 6. mail用の依存があれば、コマンド受付またはモーダル受付の入力変換へ渡す。
    if kind == InteractionType.MODAL_SUBMIT or data.get("name") == "mail":
        if (
            kind == InteractionType.MODAL_SUBMIT and dependencies.send_mail is None
        ) or (
            kind == InteractionType.APPLICATION_COMMAND
            and dependencies.mail_command is None
        ):
            raise RequestError(400, "unsupported_interaction")
        from adapters.inbound.discord.mail import accept_mail_command, accept_modal

        if kind == InteractionType.MODAL_SUBMIT:
            return accept_modal(interaction, dependencies)
        return accept_mail_command(interaction, dependencies)
    # 7. 通常コマンドでは、対応するコマンド種別と名前の形式を確認する。
    if (
        data["type"]
        not in (
            ApplicationCommandType.CHAT_INPUT,
            ApplicationCommandType.USER,
            ApplicationCommandType.MESSAGE,
        )
        or not isinstance(data.get("name"), str)
        or not data["name"]
        or len(data["name"]) > 32
    ):
        raise RequestError(400, "invalid_command")
    # 8. 履歴用データを作り、仮応答から最終返信までを行う受付処理へ渡す。
    from adapters.inbound.discord.intake import accept

    job = history_job(interaction)
    return accept(interaction, config, job, dependencies.intake)
