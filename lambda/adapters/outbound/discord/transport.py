"""Bounded HTTPS requests without redirects."""

from __future__ import annotations
from typing import TYPE_CHECKING

import json
import logging
import math
import re
from urllib.parse import urlsplit
from http.client import HTTPSConnection, HTTPException
import uuid

from domain.value_objects.discord_id import DiscordId, SNOWFLAKE_DIGITS
from application.support.time_budget import bounded_timeout
from adapters.outbound.discord.errors import DiscordError, safe_discord_error
from adapters.shared.discord.validation import bot_token
from domain.errors import Retryable, UnknownDelivery, TooLarge, WorkUnavailable
from adapters.shared.discord.component_type import ComponentType

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Any
    from application.dto.command_request import ReplyTarget
    from domain.value_objects.original_post import OriginalPost

MAX_UPLOAD = 24 * 1024 * 1024

LOGGER = logging.getLogger(__name__)


def _json_default(value: object) -> int:
    """Discordの部品種別をJSON用の整数へ変換する。"""
    if isinstance(value, ComponentType):
        return value.value
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def request(
    host: str,
    method: str,
    path: str,
    headers: Mapping[str, str],
    body: bytes | None = None,
    *,
    limit: int = 1024 * 1024,
    writing: bool = False,
    timeout: float = 5,
) -> tuple[int, bytes]:
    """時間と容量を制限してHTTPSリクエストを送信する。"""
    connection = HTTPSConnection(host, timeout=bounded_timeout(timeout))
    sent = False
    try:
        connection.request(method, path, body=body, headers=headers)
        sent = True
        if connection.sock is not None:
            connection.sock.settimeout(bounded_timeout(timeout))
        response = connection.getresponse()
        chunks, size = [], 0
        while True:
            if connection.sock is not None:
                connection.sock.settimeout(bounded_timeout(timeout))
            else:
                bounded_timeout(timeout)
            chunk = response.read1(min(64 * 1024, limit + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > limit:
                raise (
                    UnknownDelivery("response_too_large")
                    if writing
                    else TooLarge("response_too_large")
                )
        return response.status, b"".join(chunks)
    except Retryable as error:
        if writing and sent:
            raise UnknownDelivery("write_budget_exceeded") from error
        raise
    except (OSError, HTTPException) as error:
        raise (
            UnknownDelivery("discord_transport")
            if writing
            else Retryable("read_transport")
        ) from error
    finally:
        connection.close()


class Discord:
    """Discord REST APIの通信を実装する。
    JSON・multipart・応答解析を扱い、再試行可能な障害と送信結果不明を区別する。
    Bot認証とWebhook応答を分け、取得先とデータ容量を制限する。"""

    def __init__(self, token: str) -> None:
        """処理に必要な依存関係と設定を保持する。"""
        self.token = token

    def _request(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None = None,
        files: Sequence[dict[str, Any]] = (),
        *,
        webhook: bool = False,
        timeout: float = 5,
        operation: str,
    ) -> dict[str, Any]:
        """Discord APIを呼び出し、安全化したエラーを記録する。"""
        diagnostic = {"operation": operation, "method": method}
        try:
            return self._call(
                method,
                path,
                payload,
                files,
                webhook=webhook,
                timeout=timeout,
                diagnostic=diagnostic,
            )
        except Exception as error:
            safe = safe_discord_error(error)
            diagnostic["exception_type"] = type(error).__name__
            if isinstance(error, UnknownDelivery):
                level, message = (
                    (logging.WARNING, "Discord notification result is unknown")
                    if operation == "result_notification"
                    else (logging.ERROR, "Discord write result is unknown")
                )
            elif isinstance(
                error,
                (
                    Retryable,
                    DiscordError,
                    TooLarge,
                    WorkUnavailable,
                    OSError,
                    HTTPException,
                ),
            ):
                level, message = logging.WARNING, "Discord request failed"
            else:
                level, message = logging.ERROR, "Discord request failed unexpectedly"
            LOGGER.log(
                level,
                message,
                exc_info=(type(safe), safe, safe.__traceback__),
                extra=diagnostic,
            )
            raise safe from safe.__cause__

    def _call(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None,
        files: Sequence[dict[str, Any]],
        *,
        webhook: bool,
        timeout: float,
        diagnostic: dict[str, Any],
    ) -> dict[str, Any]:
        """Discord APIへ送信する本文を組み立てて応答を解析する。"""
        writing = method in ("POST", "PATCH")
        headers = {
            "User-Agent": "DiscordBot (https://github.com/A-ITC/aitc-discord-bot, 2.0)"
        }
        if not webhook:
            headers["Authorization"] = "Bot " + bot_token(self.token)
        body = None
        if payload is not None:
            data = dict(payload)
            if files:
                data["attachments"] = [
                    {
                        "id": i,
                        "filename": f["filename"],
                    }
                    for i, f in enumerate(files)
                ]
                boundary = uuid.uuid4().hex
                parts = [
                    f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n'.encode(),
                    json.dumps(
                        data, ensure_ascii=False, default=_json_default
                    ).encode(),
                    b"\r\n",
                ]
                for i, file in enumerate(files):
                    parts.extend(
                        [
                            f'--{boundary}\r\nContent-Disposition: form-data; name="files[{i}]"; filename="{file["filename"]}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode(),
                            file["data"],
                            b"\r\n",
                        ]
                    )
                parts.append(f"--{boundary}--\r\n".encode())
                body = b"".join(parts)
                headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
                if len(body) >= 25 * 1024 * 1024:
                    raise TooLarge("request_limit")
            else:
                headers["Content-Type"] = "application/json"
                body = json.dumps(
                    data, ensure_ascii=False, default=_json_default
                ).encode()
        status, raw = request(
            "discord.com",
            method,
            "/api/v10" + path,
            headers,
            body,
            writing=writing,
            timeout=timeout,
        )
        diagnostic["http_status"] = status
        try:
            result = json.loads(raw) if raw else {}
        except (ValueError, UnicodeError) as error:
            raise (
                UnknownDelivery("invalid_write_response")
                if writing
                else Retryable("invalid_read_response")
            ) from error
        if isinstance(result, dict):
            code = result.get("code")
            diagnostic["discord_code"] = code if type(code) is int else None
        if status == 429:
            if isinstance(result, dict):
                delay = result.get("retry_after")
                if (
                    type(delay) in (int, float)
                    and 0 <= delay <= 86400
                    and math.isfinite(delay)
                ):
                    diagnostic["retry_after_seconds"] = delay
            raise Retryable(
                "discord_rate_limit",
                retry_after=diagnostic.get("retry_after_seconds", 1),
            )
        if status >= 500:
            raise (
                UnknownDelivery("discord_write_5xx")
                if writing
                else Retryable("discord_read_5xx")
            )
        if status == 413 or (
            status == 400
            and isinstance(result, dict)
            and result.get("code") in (40005, 50045)
        ):
            raise TooLarge("discord_upload_limit")
        if not 200 <= status < 300:
            raise DiscordError(status, diagnostic.get("discord_code"))
        if not isinstance(result, dict):
            raise (
                UnknownDelivery("invalid_write_response")
                if writing
                else Retryable("invalid_read_response")
            )
        return result

    def channel(self, channel_id: str) -> dict[str, Any]:
        """チャンネルの情報を取得する。"""
        return self._request(
            "GET", f"/channels/{DiscordId(channel_id).value}", operation="channel_fetch"
        )

    def message(self, channel_id: str, message_id: str) -> dict[str, Any]:
        """指定した元メッセージを取得する。"""
        return self._request(
            "GET",
            f"/channels/{DiscordId(channel_id).value}/messages/{DiscordId(message_id).value}",
            operation="source_message_fetch",
        )

    def guild(self, guild_id: str) -> dict[str, Any]:
        """サーバーの情報を取得する。"""
        return self._request(
            "GET", f"/guilds/{DiscordId(guild_id).value}", operation="guild_fetch"
        )

    def current_user(self) -> dict[str, Any]:
        """認証中のBotのユーザー情報を取得する。"""
        return self._request("GET", "/users/@me", operation="current_user_fetch")

    def guild_member(self, guild_id: str, user_id: str) -> dict[str, Any]:
        """ギルド内のメンバー情報を取得する。"""
        return self._request(
            "GET",
            f"/guilds/{DiscordId(guild_id).value}/members/{DiscordId(user_id).value}",
            operation="member_fetch",
        )

    def acknowledge(self, job: ReplyTarget, payload: dict[str, Any]) -> bool:
        """Interactionの初回応答を送信する。"""
        try:
            self._request(
                "POST",
                f"/interactions/{DiscordId(job['id']).value}/{job['token']}/callback",
                payload,
                webhook=True,
                timeout=2,
                operation="initial_callback",
            )
        except DiscordError as error:
            if error.status == 400 and error.code == 40060:
                # Discord retried an interaction whose initial response already exists.
                return False
            raise
        return True

    def reply(
        self,
        job: ReplyTarget,
        payload: dict[str, Any],
        files: Sequence[dict[str, Any]] = (),
        *,
        timeout: float = 5,
    ) -> dict[str, Any]:
        """元の応答メッセージを更新する。"""
        if payload.get("flags", 0) & 32768:
            payload = {
                **payload,
                "content": None,
                "embeds": [],
                "poll": None,
            }
        return self._request(
            "PATCH",
            f"/webhooks/{job['application_id']}/{job['token']}/messages/@original",
            payload,
            files,
            webhook=True,
            timeout=timeout,
            operation="result_notification",
        )

    def post(
        self,
        job: Mapping[str, Any],
        payload: dict[str, Any],
        files: Sequence[dict[str, Any]] = (),
    ) -> dict[str, Any]:
        """準備済みの内容をチャンネルへ投稿する。"""
        return self._request(
            "POST",
            f"/channels/{DiscordId(job['channel_id']).value}/messages",
            {
                **payload,
                "nonce": job["id"][:25],
                "enforce_nonce": True,
            },
            files,
            operation="public_post",
        )

    def attachments(
        self, post: OriginalPost, per_file_limit: int = MAX_UPLOAD
    ) -> list[dict[str, str | bytes | bool]]:
        """Keep image/video URLs; download only files that File components must attach."""
        result, total = [], 0
        for index, attachment in enumerate(post.attachments):
            try:
                location = urlsplit(attachment.url)
                trusted = (
                    location.scheme == "https"
                    and location.hostname
                    in ("cdn.discordapp.com", "media.discordapp.net")
                    and location.port in (None, 443)
                    and not location.username
                    and not location.password
                    and not location.fragment
                    and re.fullmatch(
                        rf"/(?:attachments|ephemeral-attachments)/{SNOWFLAKE_DIGITS}/{SNOWFLAKE_DIGITS}/[^/]+",
                        location.path,
                    )
                )
            except ValueError:
                trusted = False
            if not trusted:
                raise Retryable("untrusted_attachment_url")
            if attachment.is_gallery:
                continue
            size = attachment.size
            limit = min(per_file_limit, MAX_UPLOAD - total)
            if type(size) is not int or size < 0 or size > limit:
                raise TooLarge("attachment_limit")
            status = None
            try:
                status, data = request(
                    location.hostname,
                    "GET",
                    location.path + ("?" + location.query if location.query else ""),
                    {},
                    limit=limit,
                )
                if status == 429 or status >= 500:
                    raise Retryable("attachment_unavailable")
                if status != 200:
                    raise WorkUnavailable()
            except Exception as error:
                safe = safe_discord_error(error)
                LOGGER.warning(
                    "Discord attachment download failed",
                    exc_info=(type(safe), safe, safe.__traceback__),
                    extra={
                        "operation": "attachment_download",
                        "http_status": status,
                        "exception_type": type(error).__name__,
                    },
                )
                raise safe from safe.__cause__
            total += len(data)
            filename = (
                f"{index}-" + re.sub(r"[^A-Za-z0-9._-]", "_", attachment.filename)[:100]
            )
            result.append(
                {
                    "filename": filename,
                    "data": data,
                    "spoiler": attachment.spoiler,
                }
            )
        return result
