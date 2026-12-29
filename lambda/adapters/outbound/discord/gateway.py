"""Discord RESTの辞書とエラーを、内側のPortの契約へ変換する。"""

from __future__ import annotations
from typing import TYPE_CHECKING

from domain.errors import (
    ExternalOperationRejected,
    RejectionReason,
    UnknownDelivery,
    WorkUnavailable,
)
from domain.value_objects.discord_id import DiscordId
from domain.value_objects.source_info import (
    ChannelInfo,
    SourceMessage,
    MemberInfo,
    PublishedMessage,
)
from .errors import DiscordError
from .models import original_post

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Any
    from adapters.outbound.discord.transport import Discord
    from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody
    from application.dto.command_request import ReplyTarget
    from domain.value_objects.original_post import OriginalPost


def rejection(error: DiscordError) -> ExternalOperationRejected:
    reason = {
        400: RejectionReason.INVALID_REQUEST,
        401: RejectionReason.AUTHENTICATION_FAILED,
        403: RejectionReason.ACCESS_DENIED,
        404: RejectionReason.NOT_FOUND,
    }.get(error.status, RejectionReason.REJECTED)
    return ExternalOperationRejected(reason)


class DiscordWorkReader:
    """作品の元投稿、チャンネル、投稿者の情報と添付ファイルを取得する。"""

    def __init__(self, client: Discord) -> None:
        """処理に必要な依存関係と設定を保持する。"""
        self.client = client

    def _read[T](
        self, operation: Callable[..., T], *args: Any, message: bool = False
    ) -> T:
        """外部データを取得し、拒否された場合は業務例外へ変換する。"""
        try:
            return operation(*args)
        except DiscordError as error:
            if error.status in (403, 404):
                # 対象メッセージの削除を確認できた場合だけ、登録作品を無効化できる。
                raise WorkUnavailable(
                    deleted=message and error.status == 404 and error.code == 10008,
                    reason=rejection(error).reason,
                ) from None
            raise rejection(error) from None

    def channel(self, channel_id: str) -> ChannelInfo:
        data = self._read(self.client.channel, channel_id)
        return ChannelInfo(data["id"], data.get("guild_id"), data.get("type") in (0, 5))

    def message(self, channel_id: str, message_id: str) -> SourceMessage:
        data = self._read(self.client.message, channel_id, message_id, message=True)
        post = (
            original_post(data)
            if data.get("content") or data.get("attachments")
            else None
        )
        return SourceMessage(data["id"], data["channel_id"], post)

    def guild_member(self, guild_id: str, user_id: str) -> MemberInfo | None:
        try:
            data = self.client.guild_member(guild_id, user_id)
        except DiscordError as error:
            if error.status == 403 or (error.status == 404 and error.code == 10007):
                return None
            raise rejection(error) from None
        return MemberInfo(data.get("nick")) if data is not None else None

    def attachments(self, post: OriginalPost) -> list[dict[str, str | bytes | bool]]:
        """元投稿の再添付ファイルを取得する。"""
        return self._read(self.client.attachments, post)


class DiscordWorkPublisher:
    """作品をチャンネルへ投稿し、必要に応じて元の応答を更新する。"""

    def __init__(self, client: Discord) -> None:
        """処理に必要な依存関係と設定を保持する。"""
        self.client = client

    def post(
        self,
        job: ExecutionJob | ScheduledMessageBody,
        payload: dict[str, Any],
        files: Sequence[dict[str, Any]] = (),
    ) -> PublishedMessage:
        """準備済みの内容をチャンネルへ投稿する。"""
        try:
            data = self.client.post(job, payload, files)
        except DiscordError as error:
            raise rejection(error) from None
        return PublishedMessage(data["id"])

    def reply(
        self,
        target: ReplyTarget,
        payload: dict[str, Any],
        files: Sequence[dict[str, Any]] = (),
    ) -> PublishedMessage:
        """元の応答メッセージを更新する。"""
        try:
            data = self.client.reply(target, payload, files)
        except DiscordError as error:
            raise rejection(error) from None
        return PublishedMessage(data["id"])


class DiscordInteractionResponder:
    """Discord Interactionの初回応答を送り、元の応答を更新する。"""

    def __init__(self, client: Discord) -> None:
        """処理に必要な依存関係と設定を保持する。"""
        self.client = client

    def acknowledge(self, target: ReplyTarget, payload: dict[str, Any]) -> bool:
        """Interactionの初回応答を送信する。"""
        try:
            return self.client.acknowledge(target, payload)
        except DiscordError as error:
            raise rejection(error) from None

    def reply(
        self,
        target: ReplyTarget,
        payload: dict[str, Any],
        *,
        files: Sequence[dict[str, Any]] = (),
        timeout: float = 5,
    ) -> dict:
        """元の応答メッセージを更新する。"""
        try:
            return self.client.reply(target, payload, files=files, timeout=timeout)
        except DiscordError as error:
            raise rejection(error) from None


class DiscordAnnouncementPublisher:
    """Discordでお知らせの投稿先を確認し、本文を送信する。"""

    def __init__(self, client: Discord) -> None:
        """Discordクライアントを受け取る。"""
        self.client = client

    def channel_guild(self, channel_id: str) -> str | None:
        """Discordから投稿先の所属サーバーIDを取得する。"""
        try:
            return self.client.channel(channel_id).get("guild_id")
        except DiscordError as error:
            raise rejection(error) from None

    def publish(self, *, job_id: str, channel_id: str, content: str) -> str:
        """本文を投稿し、Discordが返すメッセージIDを検証する。"""
        try:
            data = self.client.post(
                {
                    "id": job_id,
                    "channel_id": channel_id,
                },
                {
                    "content": content,
                    "allowed_mentions": {
                        "parse": [],
                    },
                },
            )
        except DiscordError as error:
            raise rejection(error) from None
        try:
            return DiscordId(data.get("id")).value
        except ValueError:
            raise UnknownDelivery("invalid_announcement_message_id") from None
