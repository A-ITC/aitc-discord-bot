"""SQS entry point for command and scheduled messages."""

from __future__ import annotations
from typing import TYPE_CHECKING

import logging
import os
from typing import Any

from adapters import aws_runtime as runtime
from adapters.inbound.sqs.worker_input import worker_input
from application.messages.json_body import load_body
from domain.errors import Retryable

if TYPE_CHECKING:
    from application.dto.command_execution_dto import ExecutionInputJob

LOGGER = logging.getLogger(__name__)


def _redacted_body(job: ExecutionInputJob) -> object:
    """Snapshot the validated body, masking the token wherever it is repeated."""
    token = job.get("token")

    def redact(value: object) -> object:
        """入れ子のデータに含まれる返信Tokenを伏せる。"""
        if isinstance(value, str):
            return value.replace(token, "[REDACTED]") if token else value
        if isinstance(value, dict):
            return {redact(key): redact(item) for key, item in value.items()}
        if isinstance(value, list):
            return [redact(item) for item in value]
        return value

    return redact(job)


def lambda_handler(
    event: dict[str, Any], context: object
) -> dict[str, list[dict[str, str]]]:
    """SQSレコードを処理し、再試行が必要なレコードだけを部分失敗として返す。"""
    # 1. SQS イベント全体とレコード一覧の構造、部分失敗の返却に必要なメッセージ ID を確認する。
    if (
        not isinstance(event, dict)
        or not isinstance(event.get("Records"), list)
        or any(
            not isinstance(r, dict) or not isinstance(r.get("messageId"), str)
            for r in event["Records"]
        )
    ):
        LOGGER.error("Invalid SQS event")
        raise RuntimeError("worker_invalid_event")
    try:
        from composition import execution_service

        # 2. 再利用可能な AWS クライアント・Repository 群・セッションを取得する。
        repositories, _, session = runtime.aws()
        # 3. 許可サーバーと Lambda の残り時間を渡し、実行・履歴・通知を担当する処理を組み立てる。
        service = execution_service(
            repositories,
            session,
            set(os.environ["ALLOWED_GUILD_IDS"].split(",")),
            remaining_millis=getattr(context, "get_remaining_time_in_millis", None),
        )
    except Exception:
        # 初期化の失敗は例外を記録して再送出し、バッチ全体の再試行に委ねる。
        LOGGER.exception("Command worker initialization failed")
        raise
    # 4. バッチ内の各レコードを個別に処理し、再試行が必要な SQS メッセージ ID を集める。
    failures = []
    for record in event["Records"]:
        try:
            # 5. 想定した SQS イベントから届いたレコードであることを確認する。
            if record.get("eventSource") != "aws:sqs":
                raise ValueError("Expected SQS event")
            # 6. 本文の JSON を復元し、重複キーや NaN・Infinity の指定を拒否する。
            job = load_body(record["body"])
            # 7. 形式を検証し、Tokenを伏せた本文を実行直前に記録して共通の実行管理へ渡す。
            request = worker_input(job)
            LOGGER.info(
                "SQS message execution started",
                extra={
                    "sqs_message_id": record["messageId"],
                    "sqs_body": _redacted_body(request.job),
                },
            )
            service.execute(request)
        except Retryable:
            # 再試行可能な障害は WARNING と例外トレースを記録し、このレコードを部分失敗にする。
            LOGGER.warning("Command processing will be retried", exc_info=True)
            failures.append({"itemIdentifier": record["messageId"]})
        except Exception:
            # その他の障害も例外を記録し、後続レコードの処理を継続する。
            LOGGER.exception("Command record processing failed")
            failures.append({"itemIdentifier": record["messageId"]})
    # 8. バッチの処理完了を、処理済み件数と失敗件数とともに記録する。
    LOGGER.info(
        "Command batch processing completed",
        extra={
            "processed_count": len(event["Records"]) - len(failures),
            "failed_count": len(failures),
        },
    )
    # 9. 失敗 ID を返し、イベントソースマッピングに当該レコードの再試行を委ねる。
    return {"batchItemFailures": failures}
