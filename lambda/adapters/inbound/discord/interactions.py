import json
from collections.abc import Iterable
from dataclasses import asdict

from adapters.inbound.discord.history import history_job
from adapters.config import Config
from adapters.inbound.discord.interaction_types import interaction_types
from adapters.shared.discord.application_command_type import ApplicationCommandType
from adapters.shared.discord.interaction_type import InteractionType
from adapters.inbound.discord.dependencies import InteractionDependencies
from adapters.inbound.http.responses import RequestError


def _unique_object(pairs: Iterable[tuple[str, object]]):
    """JSONのキー重複を拒否し、キーと値の組から辞書を作る。"""
    # 1. 同じキーが複数回現れたら解析を中止し、重複のない辞書だけを組み立てる。
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def _reject_constant(_: str):
    """JSON内のNaNやInfinityなどの非有限値を拒否する。"""
    # 1. JSONで許可しない非有限値が現れた時点で解析を中止する。
    raise ValueError("invalid_json_constant")


def parse_interaction(body: bytes) -> dict:
    """本文をJSONとして解析し、種別を変換したInteractionを返す。"""
    # 1. UTF-8の本文を解析し、重複キー・非有限値・過剰な入れ子はHTTP 400にする。
    try:
        interaction = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object,
                                 parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise RequestError(400, "invalid_json") from None
    # 2. 解析済みの辞書に含まれる種別をEnumへ変換する。
    return _typed_interaction(interaction)


def _typed_interaction(interaction: object):
    """種別を変換し、形式不正や過剰な入れ子をHTTP 400のエラーへ変換する。"""
    # 1. Interactionと引数の種別を変換し、変換失敗は境界の入力エラーとして返す。
    try:
        return interaction_types(interaction)
    except ValueError as error:
        raise RequestError(400, str(error)) from None
    except RecursionError:
        raise RequestError(400, "invalid_options") from None


def dispatch(interaction: dict, config: Config, dependencies: InteractionDependencies) -> dict | None:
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
    # 3. 未対応のTypeを拒否し、モーダルはmail用の識別子を持つものだけを受け付ける。
    if kind not in (InteractionType.APPLICATION_COMMAND, InteractionType.MODAL_SUBMIT):
        raise RequestError(400, "unsupported_interaction")
    if kind == InteractionType.MODAL_SUBMIT:
        modal_data = interaction.get("data")
        if (not isinstance(modal_data, dict) or not isinstance(modal_data.get("custom_id"), str)
                or not modal_data["custom_id"].startswith("mail:")):
            raise RequestError(400, "unsupported_interaction")
    # 4. Application ID・許可サーバー・実行者情報・実行コンテキストを照合する。
    application_id = interaction.get("application_id")
    guild_id = interaction.get("guild_id")
    if not isinstance(application_id, str) or not isinstance(guild_id, str):
        raise RequestError(403, "forbidden_context")
    if (application_id != config.application_id or guild_id not in config.guild_ids
            or not isinstance(interaction.get("member"), dict)
            or interaction.get("context", 0) != 0):
        raise RequestError(403, "forbidden_context")
    # 5. 処理対象のdataが辞書であることを確認する。
    data = interaction.get("data")
    if not isinstance(data, dict):
        raise RequestError(400, "invalid_command")
    # 6. mail用の依存があれば、コマンド受付またはモーダル受付の入力変換へ渡す。
    if kind == InteractionType.MODAL_SUBMIT or data.get("name") == "mail":
        if ((kind == InteractionType.MODAL_SUBMIT and dependencies.send_mail is None)
                or (kind == InteractionType.APPLICATION_COMMAND and dependencies.mail_command is None)):
            raise RequestError(400, "unsupported_interaction")
        from adapters.inbound.discord.mail import accept_mail_command, accept_modal
        if kind == InteractionType.MODAL_SUBMIT:
            return accept_modal(interaction, dependencies)
        return accept_mail_command(interaction, dependencies)
    # 7. 通常コマンドでは、対応するコマンド種別と名前の形式を確認する。
    if (data["type"] not in (ApplicationCommandType.CHAT_INPUT, ApplicationCommandType.USER, ApplicationCommandType.MESSAGE)
            or not isinstance(data.get("name"), str)
            or not data["name"] or len(data["name"]) > 32):
        raise RequestError(400, "invalid_command")
    # 8. 履歴用データを作り、仮応答から最終返信までを行う受付処理へ渡す。
    from adapters.inbound.discord.intake import accept
    job = history_job(interaction)
    return accept(interaction, config, job, dependencies.intake)
