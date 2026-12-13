"""SQS entry point for command and scheduled messages."""
import json
import logging
import os

from adapters import aws_runtime as runtime
from adapters.inbound.sqs.worker_input import worker_input

LOGGER = logging.getLogger("discord_bot.gatcha")
LOGGER.setLevel(logging.INFO)


def lambda_handler(event, context):
    """SQSレコードを検証してワーカーへ渡し、再試行が必要なメッセージIDを返す。"""
    from composition import worker_service

    # 1. 再利用可能な AWS クライアント・Repository 群・セッションを取得する。
    repositories, _, session = runtime.aws()
    # 2. 許可サーバーと Lambda の残り時間を渡し、実行・履歴・通知を担当する処理を組み立てる。
    service = worker_service(repositories, session, set(os.environ["ALLOWED_GUILD_IDS"].split(",")),
                      remaining_millis=getattr(context, "get_remaining_time_in_millis", None))
    # 3. バッチ内の各レコードを個別に処理し、失敗した SQS メッセージ ID を集める。
    failures = []
    for record in event["Records"]:
        try:
            # 4. 想定した SQS イベントから届いたレコードであることを確認する。
            if record.get("eventSource") != "aws:sqs":
                raise ValueError("Expected SQS event")
            from adapters.inbound.discord.interactions import _unique_object, _reject_constant
            # 5. 本文の JSON を復元し、重複キーや NaN・Infinity の指定を拒否する。
            job = json.loads(record["body"], object_pairs_hook=_unique_object, parse_constant=_reject_constant)
            # 6. 現行メッセージの形式を検証して入力 DTO へ変換し、共通の実行管理へ渡す。
            service.execute(worker_input(job))
            # 7. 処理完了を SQS メッセージ ID とともに記録する。
            LOGGER.info("command record=%s result=processed", record["messageId"])
        except Exception as error:
            # 本文・Token・例外本文はログへ載せず、このレコードだけを部分失敗にする。
            LOGGER.error("gatcha record=%s exception_type=%s", record["messageId"], type(error).__name__)
            failures.append({"itemIdentifier": record["messageId"]})
    # 8. 失敗 ID を返し、イベントソースマッピングに当該レコードの再試行を委ねる。
    return {"batchItemFailures": failures}
