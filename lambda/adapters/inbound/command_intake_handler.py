"""Lambda entry point for signed Discord HTTP interactions."""

import json
import logging
import time
import traceback
from pathlib import PurePath

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from adapters.config import Config
from adapters.inbound.discord.snowflake import is_snowflake
from composition import interaction_dependencies
from adapters.inbound.discord.interactions import dispatch, parse_interaction
from adapters.inbound.http.responses import RequestError, http_response
from adapters.inbound.discord.verification import raw_body, verify_request

CONFIG = Config.from_environment()
VERIFY_KEY = Ed25519PublicKey.from_public_bytes(CONFIG.public_key)
LOGGER = logging.getLogger("discord_bot")
LOGGER.setLevel(logging.INFO)
_cold_start = True


def lambda_handler(event, context):
    """HTTP入力とDiscord署名を検証し、Interactionを振り分けてHTTP応答を返す。"""
    global _cold_start
    # 1. 処理時間とリクエスト情報を記録し、次回呼び出し用にコールドスタート状態を更新する。
    started = time.perf_counter()
    record = {
        "request_id": getattr(context, "aws_request_id", None),
        "cold_start": _cold_start,
    }
    _cold_start = False
    status, reason = 500, "internal_error"
    try:
        # 2. API Gateway HTTP API v2 のイベント構造と POST /interactions の経路を確認する。
        if not isinstance(event, dict) or event.get("version") != "2.0":
            raise RequestError(400, "invalid_event")
        request_context = event.get("requestContext")
        if not isinstance(request_context, dict) or not isinstance(request_context.get("http"), dict):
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
        # 6. ログには検証済み ID と固定の ping 名だけを加え、Token や本文は含めない。
        interaction_id = interaction.get("id")
        if is_snowflake(interaction_id):
            record["interaction_id"] = interaction_id
        if isinstance(interaction.get("data"), dict) and interaction["data"].get("name") == "ping":
            record["command"] = "ping"
        # 7. 接続確認 PING に即時応答するか、共通受付へ委譲して仮応答・履歴保存・SQS 投入を行う。
        result = dispatch(interaction, CONFIG, interaction_dependencies())
        # 8. Callback 済みなら空の 202、同期応答なら結果を JSON の 200 として返す。
        if result is None:
            status, reason = 202, "acknowledged"
            response = {
                "statusCode": 202,
                "body": "",
                "isBase64Encoded": False,
            }
        else:
            response = http_response(200, result)
            status, reason = 200, "ok"
    except RequestError as error:
        # 入力や実行元の不正は、検証処理が指定した HTTP ステータスと理由へ変換する。
        status, reason = error.status, error.reason
        response = http_response(status, {"error": reason})
    except Exception as error:
        # 想定外の障害は 500 とし、秘密情報を含み得る例外本文・変数値をログへ載せない。
        record["exception_type"] = type(error).__name__
        record["stack"] = [{
            "file": PurePath(frame.filename).name,
            "line": frame.lineno,
            "function": frame.name,
        } for frame in traceback.extract_tb(error.__traceback__)]
        response = http_response(500, {"error": "internal_error"})
    # 9. 最終結果と処理時間を安全な構造化ログへ出力し、HTTP レスポンスを返す。
    record.update(status=status, result=reason, duration_ms=round((time.perf_counter() - started) * 1000, 3))
    LOGGER.log(logging.ERROR if status >= 500 else logging.INFO, json.dumps(record, ensure_ascii=False))
    return response
