"""mailコマンドと問い合わせモーダルを受け付ける。"""
import logging

from adapters.inbound.discord.command_mapper import flatten_command_data
from adapters.inbound.discord.snowflake import snowflake, timestamp_ms
from adapters.shared.discord.validation import interaction_token
from domain.errors import InvalidCommand
from domain.value_objects.mail import Inquiry, MailCategory, MailDestination

LOGGER = logging.getLogger(__name__)


def notice(text):
    """本人限定でメンションを発生させない即時返信を作る。"""
    return {
        "type": 4,
        "data": {
            "content": text,
            "flags": 64,
            "allowed_mentions": {
                "parse": [],
            },
        },
    }


def modal(user_id, guild_id, channel_id):
    """実行者と実行元を結び付けた問い合わせモーダルを作る。"""
    return {
        "type": 9,
        "data": {
            "custom_id": f"mail:{user_id}:{guild_id}:{channel_id}",
            "title": "AITCへの問い合わせ",
            "components": [
                {
                    "type": 18,
                    "label": "問い合わせのカテゴリを選択してください",
                    "component": {
                        "type": 3,
                        "custom_id": "category",
                        "required": True,
                        "min_values": 1,
                        "max_values": 1,
                        "options": [{
                            "label": category.value,
                            "value": category.name,
                        } for category in MailCategory],
                    },
                },
                {
                    "type": 18,
                    "label": "問い合わせの内容を入力してください",
                    "description": "送信者名・ユーザーID・送信元サーバーとチャンネル・送信日時をAITCの問い合わせ先へ共有します。",
                    "component": {
                        "type": 4,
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


def inquiry_input(interaction, user_id, guild_id, channel_id):
    """モーダルの部品構造と単一カテゴリを検証して問い合わせへ変換する。"""
    data = interaction["data"]
    if data.get("custom_id") != f"mail:{user_id}:{guild_id}:{channel_id}":
        raise InvalidCommand("モーダルの実行者または実行元が一致しません。")
    labels = data.get("components")
    if not isinstance(labels, list) or len(labels) != 2:
        raise InvalidCommand("モーダルの入力形式が不正です。")
    components = {}
    for label in labels:
        if not isinstance(label, dict) or label.get("type") != 18:
            raise InvalidCommand("モーダルの入力形式が不正です。")
        component = label.get("component")
        if not isinstance(component, dict) or component.get("custom_id") in components:
            raise InvalidCommand("モーダルの入力形式が不正です。")
        components[component.get("custom_id")] = component
    if set(components) != {"category", "body"}:
        raise InvalidCommand("モーダルの入力形式が不正です。")
    category, body = components["category"], components["body"]
    values = category.get("values")
    if category.get("type") != 3 or body.get("type") != 4 or not isinstance(values, list) or len(values) != 1:
        raise InvalidCommand("カテゴリを1つ選択し、本文を入力してください。")
    try:
        selected = MailCategory[values[0]]
    except (KeyError, TypeError):
        raise InvalidCommand("カテゴリを選択肢から指定してください。") from None
    member = interaction["member"]
    user = member["user"]
    name = member.get("nick") or user.get("global_name") or user.get("username") or user_id
    if not isinstance(name, str):
        raise InvalidCommand("送信者情報が不正です。")
    return Inquiry(snowflake(interaction.get("id")), user_id, name[:100], guild_id, channel_id,
                   timestamp_ms(interaction["id"]), selected, body.get("value"))


def accept_mail(interaction, dependencies):
    """モーダルを即時表示し、設定や送信は本人限定の仮応答後に処理する。"""
    try:
        snowflake(interaction.get("id"))
        interaction_token(interaction.get("token"))
        user_id = snowflake(interaction["member"].get("user", {}).get("id"))
        guild_id = snowflake(interaction.get("guild_id"))
        channel_id = snowflake(interaction.get("channel_id"))
        command = None if interaction["type"].value == 5 else flatten_command_data(interaction["data"])
        if command is not None and command["name"] == "mail send":
            if command["options"] or "target_id" in command or command["type"] != 1:
                raise InvalidCommand("mail sendに引数は指定できません。")
            # モーダルは仮応答の後では開けないため、設定の有無だけ先に読む。
            dependencies.mail().destination()
            return modal(user_id, guild_id, channel_id)
        if command is not None and (command["name"] != "mail config" or command["type"] != 1):
            raise InvalidCommand("このmailコマンドは利用できません。")
        inquiry = None if command is not None else inquiry_input(interaction, user_id, guild_id, channel_id)
        target = {
            "id": snowflake(interaction.get("id")),
            "application_id": snowflake(interaction.get("application_id")),
            "token": interaction_token(interaction.get("token")),
        }
    except ValueError as error:
        return notice(str(error) if isinstance(error, InvalidCommand) else "mailの入力形式が不正です。")
    except Exception:
        LOGGER.error("Mail modal could not be opened")
        return notice("問い合わせ先を確認できませんでした。時間をおいて再実行してください。")

    responder = dependencies.intake.responder
    if not responder.acknowledge(target, {
        "type": 5,
        "data": {
            "flags": 64,
        },
    }):
        return None
    try:
        service = dependencies.mail()
        if inquiry is not None:
            result = service.send(inquiry)
        else:
            options = command["options"]
            if set(options) != {"guild", "channel"} or "target_id" in command:
                raise InvalidCommand("送信先のguildとchannelを指定してください。")
            destination = MailDestination(snowflake(options["guild"]), snowflake(options["channel"]))
            roles = interaction["member"].get("roles", [])
            if not isinstance(roles, list):
                raise InvalidCommand("管理者ロールを確認できませんでした。")
            from application.support.time_budget import TimeBudget
            with TimeBudget(seconds=15, remaining_millis=dependencies.intake.remaining_millis).activate():
                result = service.configure(guild_id, roles, destination, target["id"])
    except InvalidCommand as error:
        result = str(error)
    except ValueError:
        result = "送信先のサーバーIDとチャンネルIDを確認してください。"
    except Exception as error:
        # 入力本文と秘密情報はログに含めない。
        LOGGER.error("Mail processing could not complete", extra={
            "exception_type": type(error).__name__,
        })
        result = ("処理結果を確認できませんでした。送信済みの可能性があるため、再送前にAITCの管理者へ確認してください。"
                  if inquiry is not None else "問い合わせ先を設定できませんでした。送信先のIDとBotの権限を確認してください。")
    try:
        responder.reply(target, {
            "content": result,
            "allowed_mentions": {
                "parse": [],
            },
        }, timeout=2)
    except Exception:
        LOGGER.error("Mail result notification failed")
    return None
