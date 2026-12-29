import base64
import binascii
import re
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from adapters.inbound.http.responses import RequestError


def raw_body(event: dict) -> bytes:
    """HTTPイベントの本文をバイト列に変換し、必要ならBase64を復号する。"""
    # 1. 本文とBase64フラグを取り出し、文字列と真偽値であることを確認する。
    body = event.get("body")
    encoded = event.get("isBase64Encoded", False)
    if not isinstance(body, str) or type(encoded) is not bool:
        raise RequestError(400, "invalid_body")
    # 2. Base64またはUTF-8から元の本文バイト列を復元する。
    try:
        return (
            base64.b64decode(body, validate=True) if encoded else body.encode("utf-8")
        )
    except (UnicodeError, ValueError, binascii.Error):
        # 本文の復元に失敗した場合はHTTP 400として拒否する。
        raise RequestError(400, "invalid_body") from None


def verify_request(
    event: dict, body: bytes, key: Ed25519PublicKey, now: float | None = None
) -> None:
    """Discordの署名とタイムスタンプを検証し、時刻差が300秒を超えたら拒否する。"""
    # 1. 署名検証に必要なHTTPヘッダーが辞書で渡されていることを確認する。
    supplied = event.get("headers")
    if not isinstance(supplied, dict):
        raise RequestError(401, "invalid_signature")
    # 2. ヘッダー名を小文字に揃え、署名用ヘッダーの重複や文字列以外の値を拒否する。
    headers = {}
    for name, value in supplied.items():
        if not isinstance(name, str):
            raise RequestError(401, "invalid_signature")
        name = name.lower()
        if name in ("x-signature-ed25519", "x-signature-timestamp"):
            if name in headers or not isinstance(value, str):
                raise RequestError(401, "invalid_signature")
            headers[name] = value
    # 3. 署名が所定の長さの16進文字列であり、タイムスタンプが数字列であることを確認する。
    signature = headers.get("x-signature-ed25519", "")
    timestamp = headers.get("x-signature-timestamp", "")
    if not re.fullmatch(r"[0-9a-fA-F]{128}", signature) or not re.fullmatch(
        r"[0-9]{1,12}", timestamp
    ):
        raise RequestError(401, "invalid_signature")
    # 4. タイムスタンプと元の本文を連結し、Discordの公開鍵で署名を検証する。
    try:
        key.verify(bytes.fromhex(signature), timestamp.encode("ascii") + body)
    except (InvalidSignature, ValueError):
        # 署名の不一致や変換失敗はHTTP 401として拒否する。
        raise RequestError(401, "invalid_signature") from None
    # 5. 現在時刻との差が前後300秒以内に収まることを確認する。
    if abs(int(time.time() if now is None else now) - int(timestamp)) > 300:
        raise RequestError(401, "expired_signature")
