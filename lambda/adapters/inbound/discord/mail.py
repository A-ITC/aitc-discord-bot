"""mailコマンドと問い合わせモーダルを受け付ける。"""

import logging
from typing import Any

from adapters.inbound.discord.command_mapper import flatten_command_data
from adapters.inbound.discord.dependencies import InteractionDependencies
from adapters.inbound.discord.intake import slash_command_usecase
from adapters.shared.discord.component_type import ComponentType
from adapters.shared.discord.validation import interaction_token
from application.dto.command_request import ReplyTarget
from application.dto.discord_modal_usecase_dto import DiscordModalUseCaseInput
from application.dto.discord_slash_command_usecase_dto import (
    DiscordSlashCommandUseCaseInput,
    MailCommandRequest,
)
from application.messages.discord_interaction_response import (
    EPHEMERAL,
    InteractionCallbackType,
)
from application.usecases.discord_modal_usecase import DiscordModalUseCase
from domain.errors import InvalidCommand
from domain.value_objects.application_command_type import ApplicationCommandType
from domain.value_objects.discord_id import DiscordId
from domain.value_objects.mail import Inquiry, MailCategory, MailDestination

LOGGER = logging.getLogger(__name__)


def notice(text: str) -> dict[str, object]:
    """本人限定でメンションを発生させない即時返信を作る。"""
    # 1. 本人限定の即時返信に案内文を設定し、メンション通知を無効にする。
    return {
        "type": InteractionCallbackType.CHANNEL_MESSAGE_WITH_SOURCE.value,
        "data": {
            "content": text,
            "flags": EPHEMERAL,
            "allowed_mentions": {
                "parse": [],
            },
        },
    }


def modal(user_id: str, guild_id: str, channel_id: str) -> dict[str, object]:
    """実行者と実行元を結び付けた問い合わせモーダルを作る。"""
    # 1. 実行者・サーバー・チャンネルを含む識別子とモーダルの基本情報を設定する。
    return {
        "type": InteractionCallbackType.MODAL.value,
        "data": {
            "custom_id": f"mail:{user_id}:{guild_id}:{channel_id}",
            "title": "AITCへの問い合わせ",
            "components": [
                # 2. 問い合わせカテゴリを一つだけ選択する必須項目を作る。
                {
                    "type": ComponentType.LABEL.value,
                    "label": "問い合わせのカテゴリを選択してください",
                    "component": {
                        "type": ComponentType.STRING_SELECT.value,
                        "custom_id": "category",
                        "required": True,
                        "min_values": 1,
                        "max_values": 1,
                        "options": [
                            {
                                "label": category.value,
                                "value": category.name,
                            }
                            for category in MailCategory
                        ],
                    },
                },
                # 3. 共有する送信者情報を案内し、1〜4,000文字の本文入力欄を作る。
                {
                    "type": ComponentType.LABEL.value,
                    "label": "問い合わせの内容を入力してください",
                    "description": "送信者名・ユーザーID・送信元サーバーとチャンネル・送信日時をAITCの問い合わせ先へ共有します。",
                    "component": {
                        "type": ComponentType.TEXT_INPUT.value,
                        "custom_id": "body",
                        "style": 2,
                        "required": True,
                        "min_length": 1,
                        "max_length": 4000,
                    },
                },
            ],
        },
    }


def inquiry_input(
    interaction: dict[str, Any], user_id: str, guild_id: str, channel_id: str
) -> Inquiry:
    """モーダルの部品構造と単一カテゴリを検証して問い合わせへ変換する。"""
    # 1. モーダルの識別子が、現在の実行者と実行元に結び付いていることを確認する。
    data = interaction["data"]
    if data.get("custom_id") != f"mail:{user_id}:{guild_id}:{channel_id}":
        raise InvalidCommand("モーダルの実行者または実行元が一致しません。")
    # 2. 入力項目が二つのLabelからなる配列であることを確認する。
    labels = data.get("components")
    if not isinstance(labels, list) or len(labels) != 2:
        raise InvalidCommand("モーダルの入力形式が不正です。")
    # 3. 各Label内の部品を識別子で集め、不正な構造や重複した識別子を拒否する。
    components = {}
    for label in labels:
        if (
            not isinstance(label, dict)
            or label.get("type") != ComponentType.LABEL.value
        ):
            raise InvalidCommand("モーダルの入力形式が不正です。")
        component = label.get("component")
        if not isinstance(component, dict) or component.get("custom_id") in components:
            raise InvalidCommand("モーダルの入力形式が不正です。")
        components[component.get("custom_id")] = component
    # 4. カテゴリと本文の存在・部品種別・選択件数を確認する。
    if set(components) != {"category", "body"}:
        raise InvalidCommand("モーダルの入力形式が不正です。")
    category, body = components["category"], components["body"]
    values = category.get("values")
    if (
        category.get("type") != ComponentType.STRING_SELECT.value
        or body.get("type") != ComponentType.TEXT_INPUT.value
        or not isinstance(values, list)
        or len(values) != 1
    ):
        raise InvalidCommand("カテゴリを1つ選択し、本文を入力してください。")
    # 5. 選択値を定義済みの問い合わせカテゴリへ変換する。
    try:
        selected = MailCategory[values[0]]
    except (KeyError, TypeError):
        raise InvalidCommand("カテゴリを選択肢から指定してください。") from None
    # 6. サーバー内の表示名を優先して送信者名を決め、文字列であることを確認する。
    member = interaction["member"]
    user = member["user"]
    name = (
        member.get("nick") or user.get("global_name") or user.get("username") or user_id
    )
    if not isinstance(name, str):
        raise InvalidCommand("送信者情報が不正です。")
    # 7. 検証済みの送信者・実行元・日時・カテゴリ・本文から問い合わせを生成する。
    interaction_id = DiscordId(interaction.get("id"))
    return Inquiry(
        interaction_id.value,
        user_id,
        name[:100],
        guild_id,
        channel_id,
        interaction_id.timestamp_ms,
        selected,
        body.get("value"),
    )


def _mail_context(interaction: dict[str, Any]) -> tuple[str, str, str, ReplyTarget]:
    """問い合わせに必要な実行者・実行元と返信先を検証する。"""
    # 1. 実行者・サーバー・チャンネルのIDをDiscordの形式で検証する。
    user_id = DiscordId(interaction["member"].get("user", {}).get("id")).value
    guild_id = DiscordId(interaction.get("guild_id")).value
    channel_id = DiscordId(interaction.get("channel_id")).value
    # 2. Interaction ID・Application ID・Tokenを検証し、返信先情報へまとめる。
    target: ReplyTarget = {
        "id": DiscordId(interaction.get("id")).value,
        "application_id": DiscordId(interaction.get("application_id")).value,
        "token": interaction_token(interaction.get("token")),
    }
    return user_id, guild_id, channel_id, target


def _mail_command_input(interaction: dict[str, Any]) -> MailCommandRequest:
    """mailコマンドの形式を検証し、表示要求または設定要求へ変換する。"""
    # 1. 実行元と返信先を検証し、コマンドの階層と引数を平坦化する。
    user_id, guild_id, channel_id, target = _mail_context(interaction)
    command = flatten_command_data(interaction["data"])
    # 2. mail sendでは余分な引数や対象IDを拒否し、モーダル表示要求を返す。
    if command["name"] == "mail send":
        if (
            command["options"]
            or "target_id" in command
            or command["type"] != ApplicationCommandType.CHAT_INPUT.value
        ):
            raise InvalidCommand("mail sendに引数は指定できません。")
        return MailCommandRequest(
            target, user_id, guild_id, channel_id, open_modal=True
        )
    # 3. 表示要求以外はSlash Commandのmail configだけを受け付ける。
    if (
        command["name"] != "mail config"
        or command["type"] != ApplicationCommandType.CHAT_INPUT.value
    ):
        raise InvalidCommand("このmailコマンドは利用できません。")

    # 4. 設定引数の不備は仮応答後に通知するため、検証結果を保持する変数を用意する。
    destination, roles, failure = None, [], None
    try:
        # 5. 送信先の必須引数とIDの形式を検証し、設定値へ変換する。
        options = command["options"]
        if set(options) != {"guild", "channel"} or "target_id" in command:
            raise InvalidCommand("送信先のguildとchannelを指定してください。")
        destination = MailDestination(
            DiscordId(options["guild"]).value, DiscordId(options["channel"]).value
        )
        # 6. 設定操作の権限確認へ渡すロール情報が配列であることを確認する。
        roles = interaction["member"].get("roles", [])
        if not isinstance(roles, list):
            raise InvalidCommand("管理者ロールを確認できませんでした。")
    except InvalidCommand as error:
        # 入力エラーの案内文を保持し、設定Serviceへ進まず仮応答後に通知できるようにする。
        failure = str(error)
    except ValueError:
        # 値の変換に失敗した場合は、送信先IDの確認を促す案内文を保持する。
        failure = "送信先のサーバーIDとチャンネルIDを確認してください。"
    # 7. 設定値・ロール・検証エラーをまとめた設定要求を返す。
    return MailCommandRequest(
        target,
        user_id,
        guild_id,
        channel_id,
        open_modal=False,
        destination=destination,
        roles=roles if isinstance(roles, list) else [],
        failure=failure,
    )


def accept_mail_command(
    interaction: dict[str, Any], dependencies: InteractionDependencies
) -> dict[str, object] | None:
    """mailコマンドをDTOへ変換し、APPLICATION_COMMANDのUsecaseへ渡す。"""
    # 1. mailの受信内容を検証し、Slash Commandの専用DTOへ変換する。
    try:
        request = DiscordSlashCommandUseCaseInput(_mail_command_input(interaction))
    except ValueError as error:
        # 入力不正は本人限定の即時返信で案内する。
        return notice(
            str(error)
            if isinstance(error, InvalidCommand)
            else "mailの入力形式が不正です。"
        )
    except Exception:
        # 想定外の入力変換失敗は本文をログへ含めず、再実行を案内する。
        LOGGER.error("Mail modal could not be opened")
        return notice(
            "問い合わせ先を確認できませんでした。時間をおいて再実行してください。"
        )
    # 2. 通常コマンドと共通のUsecaseへ、mailの遅延取得を渡して実行する。
    output = slash_command_usecase(
        dependencies.intake, mail_command=dependencies.mail_command
    ).execute(request)
    # 3. 案内文は本人限定の即時返信へ変換し、それ以外はモーダルなどの応答を返す。
    return notice(output.message) if output.message is not None else output.response


def accept_modal(
    interaction: dict[str, Any], dependencies: InteractionDependencies
) -> dict[str, object] | None:
    """モーダルを検証済みDTOへ変換し、MODAL_SUBMITのUsecaseへ渡す。"""
    # 1. 実行者・実行元・入力項目を検証し、問い合わせをモーダル専用DTOへまとめる。
    try:
        user_id, guild_id, channel_id, target = _mail_context(interaction)
        request = DiscordModalUseCaseInput(
            target, inquiry_input(interaction, user_id, guild_id, channel_id)
        )
    except ValueError as error:
        # 入力不正は本人限定の即時返信で案内し、問い合わせ送信へ進まない。
        return notice(
            str(error)
            if isinstance(error, InvalidCommand)
            else "mailの入力形式が不正です。"
        )
    except Exception:
        # 想定外の入力変換失敗は本文をログへ含めず、再実行を案内する。
        LOGGER.error("Mail modal could not be opened")
        return notice(
            "問い合わせ先を確認できませんでした。時間をおいて再実行してください。"
        )
    # 2. 仮応答・送信・最終返信を専用Usecaseへ委譲し、同期応答の本文は返さない。
    DiscordModalUseCase(
        send_mail=dependencies.send_mail, responder=dependencies.intake.responder
    ).execute(request)
    return None
