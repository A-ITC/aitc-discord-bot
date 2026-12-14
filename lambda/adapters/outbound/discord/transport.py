"""Bounded HTTPS requests without redirects."""
import json
import logging
import re
from urllib.parse import urlsplit
from http.client import HTTPSConnection, HTTPException
import uuid

from adapters.inbound.discord.snowflake import SNOWFLAKE_DIGITS, snowflake
from application.support.time_budget import bounded_timeout
from adapters.outbound.discord.errors import DiscordError
from domain.errors import Retryable, UnknownDelivery, TooLarge, WorkUnavailable
from adapters.shared.discord.component_type import ComponentType

MAX_UPLOAD = 24 * 1024 * 1024

LOGGER = logging.getLogger(__name__)


def _json_default(value):
    if isinstance(value, ComponentType):
        return value.value
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def request(host, method, path, headers, body=None, *, limit=1024 * 1024, writing=False, timeout=5):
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
                raise UnknownDelivery("response_too_large") if writing else TooLarge("response_too_large")
        return response.status, b"".join(chunks)
    except Retryable as error:
        if writing and sent:
            raise UnknownDelivery("write_budget_exceeded") from error
        raise
    except (OSError, HTTPException) as error:
        raise (UnknownDelivery("discord_transport") if writing else Retryable("read_transport")) from error
    finally:
        connection.close()


class Discord:
    """Discord REST APIの通信を実装する。
    JSON・multipart・応答解析を扱い、再試行可能な障害と送信結果不明を区別する。
    Bot認証とWebhook応答を分け、取得先とデータ容量を制限する。"""
    def __init__(self, token):
        self.token = token

    def call(self, method, path, payload=None, files=(), *, webhook=False, timeout=5, operation="discord_request"):
        diagnostic = {"operation": operation, "method": method}
        try:
            return self._call(method, path, payload, files, webhook=webhook, timeout=timeout, diagnostic=diagnostic)
        except UnknownDelivery:
            if operation == "result_notification":
                LOGGER.warning("Discord notification result is unknown", exc_info=True, extra=diagnostic)
            else:
                LOGGER.exception("Discord write result is unknown", extra=diagnostic)
            raise
        except (Retryable, DiscordError, TooLarge, WorkUnavailable, OSError, HTTPException):
            LOGGER.warning("Discord request failed", exc_info=True, extra=diagnostic)
            raise
        except Exception:
            LOGGER.exception("Discord request failed unexpectedly", extra=diagnostic)
            raise

    def _call(self, method, path, payload, files, *, webhook, timeout, diagnostic):
        writing = method in ("POST", "PATCH")
        headers = {"User-Agent": "DiscordBot (https://github.com/A-ITC/aitc-discord-bot, 2.0)"}
        if not webhook:
            headers["Authorization"] = "Bot " + self.token
        body = None
        if payload is not None:
            data = dict(payload)
            if files:
                data["attachments"] = [{
                    "id": i,
                    "filename": f["filename"],
                } for i, f in enumerate(files)]
                boundary = uuid.uuid4().hex
                parts = [f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\nContent-Type: application/json\r\n\r\n".encode(),
                         json.dumps(data, ensure_ascii=False, default=_json_default).encode(), b"\r\n"]
                for i, file in enumerate(files):
                    parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="files[{i}]"; filename="{file["filename"]}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode(), file["data"], b"\r\n"])
                parts.append(f"--{boundary}--\r\n".encode())
                body = b"".join(parts)
                headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
                if len(body) >= 25 * 1024 * 1024:
                    raise TooLarge("request_limit")
            else:
                headers["Content-Type"] = "application/json"
                body = json.dumps(data, ensure_ascii=False, default=_json_default).encode()
        status, raw = request("discord.com", method, "/api/v10" + path, headers, body, writing=writing, timeout=timeout)
        diagnostic["http_status"] = status
        try:
            result = json.loads(raw) if raw else {}
        except (ValueError, UnicodeError) as error:
            raise (UnknownDelivery("invalid_write_response") if writing else Retryable("invalid_read_response")) from error
        if isinstance(result, dict):
            diagnostic["discord_code"] = result.get("code")
        if status == 429:
            if isinstance(result, dict):
                diagnostic["retry_after_seconds"] = result.get("retry_after")
            raise Retryable("discord_rate_limit")
        if status >= 500:
            raise (UnknownDelivery("discord_write_5xx") if writing else Retryable("discord_read_5xx"))
        if status == 413 or (status == 400 and isinstance(result, dict) and result.get("code") in (40005, 50045)):
            raise TooLarge("discord_upload_limit")
        if not 200 <= status < 300:
            raise DiscordError(status, diagnostic.get("discord_code"))
        if not isinstance(result, dict):
            raise (UnknownDelivery("invalid_write_response") if writing else Retryable("invalid_read_response"))
        return result

    def channel(self, channel_id):
        return self.call("GET", f"/channels/{snowflake(channel_id)}", operation="channel_fetch")

    def message(self, channel_id, message_id):
        return self.call("GET", f"/channels/{snowflake(channel_id)}/messages/{snowflake(message_id)}", operation="source_message_fetch")

    def guild_member(self, guild_id, user_id):
        try:
            return self.call("GET", f"/guilds/{snowflake(guild_id)}/members/{snowflake(user_id)}", operation="member_fetch")
        except DiscordError as error:
            if error.status == 403 or (error.status == 404 and error.code == 10007):
                # Nicknames are optional; a departed/inaccessible member must not hide a work.
                return None
            raise

    def acknowledge(self, job, payload) -> bool:
        try:
            self.call("POST", f"/interactions/{snowflake(job['id'])}/{job['token']}/callback",
                      payload, webhook=True, timeout=2, operation="initial_callback")
        except DiscordError as error:
            if error.status == 400 and error.code == 40060:
                # Discord retried an interaction whose initial response already exists.
                return False
            raise
        return True

    def reply(self, job, payload, files=(), *, timeout=5):
        if payload.get("flags", 0) & 32768:
            payload = {
                **payload,
                "content": None,
                "embeds": [],
                "poll": None,
            }
        return self.call("PATCH", f"/webhooks/{job['application_id']}/{job['token']}/messages/@original",
                         payload, files, webhook=True, timeout=timeout, operation="result_notification")

    def post(self, job, payload, files=()):
        return self.call("POST", f"/channels/{snowflake(job['channel_id'])}/messages",
                         {
                             **payload,
                             "nonce": job["id"][:25],
                             "enforce_nonce": True,
                         }, files, operation="public_post")

    def attachments(self, post, per_file_limit=MAX_UPLOAD):
        """Keep image/video URLs; download only files that File components must attach."""
        result, total = [], 0
        for index, attachment in enumerate(post.attachments):
            try:
                location = urlsplit(attachment.url)
                trusted = (location.scheme == "https" and location.hostname in ("cdn.discordapp.com", "media.discordapp.net")
                    and location.port in (None, 443) and not location.username and not location.password
                    and not location.fragment
                    and re.fullmatch(rf"/(?:attachments|ephemeral-attachments)/{SNOWFLAKE_DIGITS}/{SNOWFLAKE_DIGITS}/[^/]+", location.path))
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
                status, data = request(location.hostname, "GET", location.path + ("?" + location.query if location.query else ""),
                                       {}, limit=limit)
                if status == 429 or status >= 500:
                    raise Retryable("attachment_unavailable")
                if status != 200:
                    raise WorkUnavailable()
            except Exception:
                LOGGER.warning("Discord attachment download failed", exc_info=True,
                               extra={"operation": "attachment_download", "http_status": status})
                raise
            total += len(data)
            filename = f"{index}-" + re.sub(r"[^A-Za-z0-9._-]", "_", attachment.filename)[:100]
            result.append({
                "filename": filename,
                "data": data,
                "spoiler": attachment.spoiler,
            })
        return result
