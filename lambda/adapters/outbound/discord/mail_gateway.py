"""問い合わせ先の権限検証とDiscordへの投稿を行う。"""

from __future__ import annotations
from typing import TYPE_CHECKING

from datetime import datetime, timezone

from domain.value_objects.discord_id import DiscordId
from adapters.outbound.discord.errors import DiscordError
from adapters.outbound.discord.gateway import rejection
from domain.errors import InvalidCommand, UnknownDelivery

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Any
    from adapters.outbound.discord.transport import Discord
    from domain.value_objects.mail import Inquiry, MailDestination

REQUIRED_PERMISSIONS = (1 << 10) | (1 << 11) | (1 << 14)


def can_post(
    guild: Mapping[str, Any],
    member: Mapping[str, Any],
    channel: Mapping[str, Any],
    user_id: str,
) -> bool:
    """Botのロールとチャンネル上書きから閲覧・送信・埋め込み権限を求める。"""
    role_ids = set(member["roles"]) | {guild["id"]}
    permissions = 0
    for role in guild["roles"]:
        if role["id"] in role_ids:
            permissions |= int(role["permissions"])
    if user_id == guild.get("owner_id") or permissions & (1 << 3):
        return True
    overwrites = channel.get("permission_overwrites", [])
    # everyone、ロールの和集合、個人の順で上書きを適用する。
    groups = [
        [
            value
            for value in overwrites
            if value["type"] == 0 and value["id"] == guild["id"]
        ],
        [
            value
            for value in overwrites
            if value["type"] == 0 and value["id"] in role_ids - {guild["id"]}
        ],
        [
            value
            for value in overwrites
            if value["type"] == 1 and value["id"] == user_id
        ],
    ]
    for group in groups:
        allow, deny = 0, 0
        for value in group:
            allow |= int(value["allow"])
            deny |= int(value["deny"])
        permissions = (permissions & ~deny) | allow
    return permissions & REQUIRED_PERMISSIONS == REQUIRED_PERMISSIONS


class DiscordMailGateway:
    """Botの権限を確認し、問い合わせを1件の埋め込みとして投稿する。"""

    def __init__(self, client: Discord) -> None:
        """既存のDiscord通信クライアントを受け取る。"""
        self.client = client

    def _read(
        self, operation: Callable[..., dict[str, Any]], *args: str
    ) -> dict[str, Any]:
        """Discordの読み取り拒否を安全な業務例外へ変換する。"""
        try:
            return operation(*args)
        except DiscordError as error:
            raise rejection(error) from None

    def validate(self, destination: MailDestination) -> None:
        """通常テキストチャンネルであることと必要なBot権限を検証する。"""
        guild_id, channel_id = (
            DiscordId(destination.guild_id).value,
            DiscordId(destination.channel_id).value,
        )
        channel = self._read(self.client.channel, channel_id)
        if channel.get("guild_id") != guild_id or channel.get("type") != 0:
            raise InvalidCommand(
                "送信先サーバーの通常テキストチャンネルを指定してください。"
            )
        guild = self._read(self.client.guild, guild_id)
        bot = self._read(self.client.current_user)
        member = self._read(self.client.guild_member, guild_id, bot["id"])
        if member.get("communication_disabled_until"):
            until = datetime.fromisoformat(
                member["communication_disabled_until"].replace("Z", "+00:00")
            )
            if until > datetime.now(timezone.utc):
                raise InvalidCommand("Botがタイムアウト中のため投稿できません。")
        if not can_post(guild, member, channel, bot["id"]):
            raise InvalidCommand(
                "Botに送信先の閲覧・メッセージ送信・埋め込みリンクの権限が必要です。"
            )

    def send(self, inquiry: Inquiry, destination: MailDestination) -> str:
        """送信元の名前を取得し、本文と識別情報を通知なしで一度だけ投稿する。"""
        guild = self._read(self.client.guild, inquiry.guild_id)
        channel = self._read(self.client.channel, inquiry.channel_id)
        payload = {
            "allowed_mentions": {
                "parse": [],
            },
            "embeds": [
                {
                    "title": "AITCへの問い合わせ",
                    "description": inquiry.body,
                    "timestamp": datetime.fromtimestamp(
                        inquiry.timestamp_ms / 1000, timezone.utc
                    ).isoformat(),
                    "fields": [
                        {
                            "name": "カテゴリ",
                            "value": inquiry.category.value,
                        },
                        {
                            "name": "送信者",
                            "value": f"{inquiry.user_name}\nユーザーID: {inquiry.user_id}",
                        },
                        {
                            "name": "送信元サーバー",
                            "value": f"{guild['name']}\nID: {inquiry.guild_id}",
                        },
                        {
                            "name": "送信元チャンネル",
                            "value": f"{channel['name']}\nID: {inquiry.channel_id}",
                        },
                    ],
                }
            ],
        }
        try:
            data = self.client.post(
                {
                    "id": inquiry.interaction_id,
                    "channel_id": destination.channel_id,
                },
                payload,
            )
        except DiscordError as error:
            raise rejection(error) from None
        try:
            return DiscordId(data["id"]).value
        except (KeyError, ValueError, TypeError):
            raise UnknownDelivery("invalid_mail_response") from None
