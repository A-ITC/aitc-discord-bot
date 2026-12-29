"""Lambda entry point for signed Discord HTTP interactions."""

from __future__ import annotations

import logging
import time
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from adapters.config import Config
from composition import interaction_dependencies
from adapters.inbound.discord.interactions import dispatch, parse_interaction
from adapters.inbound.http.responses import RequestError, http_response
from adapters.inbound.discord.verification import raw_body, verify_request

CONFIG = Config.from_environment()
VERIFY_KEY = Ed25519PublicKey.from_public_bytes(CONFIG.public_key)
LOGGER = logging.getLogger(__name__)
_cold_start = True


def lambda_handler(event: dict[str, Any], context: object) -> dict[str, object]:
    """HTTP入力と署名を検証し、Interactionを処理してHTTP応答を返す。"""
    global _cold_start
    # 1. 処理時間の計測を開始し、今回のコールドスタート状態を保存して次回用に更新する。
    started = time.perf_counter()
    cold_start = _cold_start
    _cold_start = False
    try:
        # 2. API Gateway HTTP API v2 のイベント構造と POST /interactions の経路を確認する。
        if not isinstance(event, dict) or event.get("version") != "2.0":
            raise RequestError(400, "invalid_event")
        request_context = event.get("requestContext")
        if not isinstance(request_context, dict) or not isinstance(
            request_context.get("http"), dict
        ):
            raise RequestError(400, "invalid_event")
        http = request_context["http"]
        if http.get("method") != "POST" or event.get("rawPath") != "/interactions":
            raise RequestError(404, "not_found")
        # 3. 必要なら Base64 を復元し、署名対象となる元の本文バイト列を取得する。
        body = raw_body(event)
        # 4. JSON を解析する前に Discord の署名と署名タイムスタンプを検証する。
        verify_request(event, body, VERIFY_KEY)
        # 5. JSON を解析し、重複キー・不正な数値・Interaction の種別を検証する。
        interaction = parse_interaction(body)
        # 6. 接続確認 PING に即時応答するか、仮応答・履歴保存・共通実行・最終返信を行う。
        result = dispatch(
            interaction,
            CONFIG,
            interaction_dependencies(
                remaining_millis=getattr(context, "get_remaining_time_in_millis", None)
            ),
        )
        # 7. Callback 済みなら空の 202、同期応答なら結果を JSON の 200 として返す。
        if result is None:
            status, reason = 202, "acknowledged"
            response = {"statusCode": 202, "body": "", "isBase64Encoded": False}
        else:
            status, reason = 200, "ok"
            response = http_response(200, result)
    except RequestError as error:
        # 入力や実行元の不正は例外を記録し、検証処理が指定した HTTP ステータスと理由を返す。
        LOGGER.warning(
            "Interaction request was rejected",
            exc_info=True,
            extra={"http_status": error.status, "reason": error.reason},
        )
        return http_response(error.status, {"error": error.reason})
    except Exception:
        # 想定外の障害は説明と例外トレースを記録し、HTTP 500 を返す。
        LOGGER.exception("Interaction processing failed", extra={"http_status": 500})
        return http_response(500, {"error": "internal_error"})
    # 8. 完了結果・処理時間・コールドスタートの有無を記録し、HTTP レスポンスを返す。
    LOGGER.info(
        "Interaction request completed",
        extra={
            "http_status": status,
            "result": reason,
            "cold_start": cold_start,
            "duration_ms": round((time.perf_counter() - started) * 1000, 3),
        },
    )
    return response
