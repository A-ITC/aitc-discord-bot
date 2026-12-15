"""Discord RESTの辞書とエラーを、内側のPortの契約へ変換する。"""
from domain.errors import ExternalOperationRejected, RejectionReason, WorkUnavailable
from domain.value_objects.source_info import ChannelInfo, SourceMessage, MemberInfo, PublishedMessage
from .errors import DiscordError
from .models import original_post


def rejection(error: DiscordError) -> ExternalOperationRejected:
    reason = {
        400: RejectionReason.INVALID_REQUEST,
        401: RejectionReason.AUTHENTICATION_FAILED,
        403: RejectionReason.ACCESS_DENIED,
        404: RejectionReason.NOT_FOUND,
    }.get(error.status, RejectionReason.REJECTED)
    return ExternalOperationRejected(reason)


class DiscordWorkReader:
    def __init__(self, client):
        self.client = client

    def _read(self, operation, *args, message=False):
        try:
            return operation(*args)
        except DiscordError as error:
            if error.status in (403, 404):
                # 対象メッセージの削除を確認できた場合だけ、登録作品を無効化できる。
                raise WorkUnavailable(deleted=message and error.status == 404 and error.code == 10008,
                                      reason=rejection(error).reason) from None
            raise rejection(error) from None

    def channel(self, channel_id: str) -> ChannelInfo:
        data = self._read(self.client.channel, channel_id)
        return ChannelInfo(data["id"], data.get("guild_id"), data.get("type") in (0, 5))

    def message(self, channel_id: str, message_id: str) -> SourceMessage:
        data = self._read(self.client.message, channel_id, message_id, message=True)
        post = original_post(data) if data.get("content") or data.get("attachments") else None
        return SourceMessage(data["id"], data["channel_id"], post)

    def guild_member(self, guild_id: str, user_id: str) -> MemberInfo | None:
        try:
            data = self.client.guild_member(guild_id, user_id)
        except DiscordError as error:
            if error.status == 403 or (error.status == 404 and error.code == 10007):
                return None
            raise rejection(error) from None
        return MemberInfo(data.get("nick")) if data is not None else None

    def attachments(self, post):
        return self._read(self.client.attachments, post)


class DiscordWorkPublisher:
    def __init__(self, client):
        self.client = client

    def post(self, job, payload, files=()) -> PublishedMessage:
        try:
            data = self.client.post(job, payload, files)
        except DiscordError as error:
            raise rejection(error) from None
        return PublishedMessage(data["id"])

    def reply(self, target, payload, files=()) -> PublishedMessage:
        try:
            data = self.client.reply(target, payload, files)
        except DiscordError as error:
            raise rejection(error) from None
        return PublishedMessage(data["id"])


class DiscordInteractionResponder:
    def __init__(self, client):
        self.client = client

    def acknowledge(self, target, payload) -> bool:
        try:
            return self.client.acknowledge(target, payload)
        except DiscordError as error:
            raise rejection(error) from None

    def reply(self, target, payload, *, files=(), timeout=5) -> dict:
        try:
            return self.client.reply(target, payload, files=files, timeout=timeout)
        except DiscordError as error:
            raise rejection(error) from None
