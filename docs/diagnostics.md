# 障害ログと調査手順

各モジュールで `logging.getLogger(__name__)` を取得し、標準の `info`・`warning`・`error`・`exception` を直接呼び出します。追加情報は出力箇所で `extra` に指定します。独自の出力ラッパー、項目の許可リスト・検証・破棄、ログ用コンテキスト、ジョブIDの付与は行いません。

```python
LOGGER = logging.getLogger(__name__)

try:
    queue.enqueue(job)
except Exception:
    LOGGER.exception("Command enqueue failed", extra={"intake_status": "enqueue_unknown"})
    raise
```

`exception` は短い説明と例外本文・トレースバックをERRORで記録します。WARNINGなど別のレベルで例外を記録する場合は `exc_info=True` を使います。例外が存在しないUNKNOWNや通知期限切れでは、説明と必要な追加情報だけを出します。

例外本文・通常のトレースバックと例外チェーンはそのまま記録します。例外内容のマスキングや切り詰めは行いません。受信イベント・Token・投稿本文・添付・APIパスをログの追加情報へ一括で渡すことはしません。

## Lambdaの出力設定

3つのLambdaに `LoggingConfig.LogFormat: JSON` と `ApplicationLogLevel: INFO` を設定します。JSONへの整形と時刻・レベル・LambdaのrequestIdの付与はLambda標準機能に任せます。アプリケーション側でLoggerのレベル設定やJSON文字列化を行いません。詳細調査でレベルを変える場合はCloudFormationの `ApplicationLogLevel` を変更します。独自の `LOG_LEVEL` 環境変数は使用しません。

CloudWatchでは `message` が短い説明、`errorType`・`errorMessage`・`stackTrace` が例外の詳細です。`extra` の項目もJSONへ追加されます。[AWSのPythonログ仕様](https://docs.aws.amazon.com/lambda/latest/dg/python-logging.html)

| レベル | 主な用途 |
| --- | --- |
| INFO | 受付・HTTP・SQSバッチ・結果通知・定時投入の完了、想定内のコマンド拒否 |
| WARNING | 再試行可能な障害、Discord API拒否、HTTP入力拒否、通知期限切れ |
| ERROR | 初期化失敗、予期しない例外、公開投稿の成否不明、定時投入失敗 |

正常系の細かな段階ログや作品の除外・無効化ログは出しません。ジョブを横断する相関情報はなく、異常に到達した箇所と例外内容の把握を目的にします。ジョブIDによる履歴キーと重複送信防止の仕組みは業務処理で引き続き使用します。

## CloudWatchで調べる

対象の時間範囲と次のロググループを選びます。

- `/aws/lambda/<StackName>-command-intake`
- `/aws/lambda/<StackName>-command-worker`
- `/aws/lambda/<StackName>-gatcha-scheduler`

```text
fields @timestamp, @log, requestId, level, message, errorType, errorMessage, stackTrace,
       operation, http_status, discord_code, intake_status, business_status, queued_count
| filter level in ["WARNING", "ERROR"]
| sort @timestamp desc
| limit 200
```

`requestId` はLambdaが付与する1回の呼び出しのIDです。必要に応じてその値で絞り込み、同じ呼び出しの完了ログやランタイムログを確認します。別Lambdaへのジョブ追跡には使用しません。

| 説明・追加情報 | 確認する内容 |
| --- | --- |
| Command receipt could not be saved / intake_status=receipt_failed | Callback後の履歴保存失敗。キュー投入は未実行。履歴自体がない場合もある |
| Command enqueue failed / intake_status=enqueue_unknown | SQS投入結果が不明。投入に成功していた可能性も含めて保存履歴を確認 |
| Command worker initialization failed | AWSクライアント・依存生成・設定の失敗。例外本文のAWSコードやトレースを確認 |
| Command processing will be retried | 例外本文のdiscord_rate_limit、preparation_budget、guild_busyなどから原因を確認 |
| Command record processing failed | 不正JSON・形式不正・その他の例外。トレースで発生箇所を確認。該当レコードはSQSで再試行される |
| Discord request failed / Discord write result is unknown | operation・http_status・discord_code・例外本文を確認。429では取得できる場合にretry_after_secondsも記録 |
| Scheduled command enqueue failed | scheduled_at・queued_count・channel_idを確認。queued_countは失敗対象を含まない投入成功確認数 |

Discordのoperationは `initial_callback`、`source_message_fetch`、`channel_fetch`、`member_fetch`、`attachment_download`、`public_post`、`result_notification` です。HTTPの202やSQSのバッチ完了ログは、業務操作の成功を保証しません。業務結果はコマンド履歴・配信履歴を確認します。

定時起動の完了ログは `queued_count` と `result` を記録します。`outside_window` は実行窓外、`no_targets` は該当タイマーなしです。途中失敗は例外を再送出し、従来どおり起動全体を再試行します。

## UNKNOWN・通知期限切れ・DLQ

1. `business_status=UNKNOWN` のERRORは公開投稿の成否不明です。説明・例外トレース・Discordの実メッセージ・配信履歴を照合します。送信中のリース切れでは例外がないため説明とreasonを確認します。UNKNOWNを機械的にリセットして再送しません。
2. `Result notification expired; notification will not be retried` はWARNINGです。business_statusは元のSUCCESS／FAILED／EXPIREDで、履歴のresultはnotification_expiredです。通知期限切れを理由に業務操作を再適用しません。
3. `Result notification ...` の再試行ログは保存済み結果の通知だけを再試行する経路です。既に反映した管理操作や公開投稿は繰り返しません。
4. DLQ増加時は発生時間帯のワーカーのWARNING／ERRORと保存履歴を確認します。通常キューは最大5回受信でDLQへ移動します。権限・設定・通信障害を解消してから、元の実行期限・通知期限・送信状態を確認し、再投入の可否を判断します。
5. 完了ログがない場合はLambdaのタイムアウト・強制終了も確認します。細かな段階ログはないため、履歴と実投稿を併せて確認します。

実環境のJSON形式とCloudWatch検索はデプロイ後に確認してください。ローカルテストは標準LogRecordの説明・extra・例外情報と、既存の復旧動作を確認します。
