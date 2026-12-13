# 障害ログと調査手順

受付・ワーカー・定時起動のアプリケーションログは、1行1つのJSONオブジェクトです。Lambdaの既存のテキスト形式のログ出力に載せます。CloudWatch Logs InsightsはLambdaログ内の最初のJSONを項目として自動検出します。[AWSの項目検出仕様](https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/CWL_AnalyzeLogData-discoverable-fields.html)

## 項目とログレベル

取得できた項目だけを記録します。入力形式を検証できなかったSQS本文からジョブIDやコマンド名は取り出しません。

| 項目 | 意味 |
| --- | --- |
| `event` / `stage` / `level` | イベント名、処理段階、ログレベル |
| `request_id` | Lambdaの呼び出しID。別Lambdaの呼び出しでは変わる |
| `job_id` | 手動操作はInteraction ID、定時投稿は予定時刻・投稿先ギルドから作る24桁のハッシュ |
| `message_id` / `receive_count` | SQSメッセージID、ApproximateReceiveCount |
| `kind` / `command` | commandまたはscheduled、許可リスト内のコマンド名 |
| `guild_id` / `channel_id` / `source_guild_id` | 形式検証済みのギルド・チャンネルID |
| `processing_status` | HTTP応答の扱い、またはSQSのprocessed／retry。業務結果とは別 |
| `intake_status` | queued／receipt_failed／enqueue_unknown |
| `status` / `business_status` | 保存した実行状態、業務結果。NOTIFYINGではbusiness_statusが通知予定の確定結果を示す |
| `notification_status` / `retry_scope` | sent／expired、business／notification |
| `reason_code` / `manual_review` | 固定の理由コード、UNKNOWNでの手動確認要否 |
| `exception_type` / `stack` | 例外型、最大12フレームのファイル名・行番号・関数名 |
| `duration_ms` / `remaining_ms` | 当該処理の経過時間、取得できる場合のLambda残り時間。受付の段階完了ログはCallback開始からの累積時間 |
| `operation` / `method` / `http_status` / `discord_code` | 固定のDiscord操作名、HTTPメソッド・ステータス、数値エラーコード |
| `invalid_fields` / `retry_after_seconds` | 許可した検証エラーのフィールド名、429の応答本文から取得できる安全な待機秒数 |
| `aws_service` / `aws_operation` / `aws_error_code` / `aws_request_id` | AWSの診断情報。既知の操作からサービスを特定し、未登録のエラーコードはOtherとして記録 |
| `scheduled_at` / `queued_count` | 検証済みの予定時刻（Unix秒）、当該起動で投入成功を確認した件数 |

主要な処理結果と状態保存はINFO、Discord通信成功の詳細はDEBUGです。再試行可能な通信障害・競合・通知期限切れはWARNING、UNKNOWN・AWS初期化失敗・予期しない障害などはERRORです。想定内の入力拒否、期限切れ、設定変更によるSKIPPEDはINFOです。定時実行の投入失敗は途中失敗を見落とさないようERRORにします。

既定はINFOです。詳細調査時は対象Lambdaの環境変数 `LOG_LEVEL=DEBUG` をCloudFormationのテンプレートに設定して適用します。調査後はINFOへ戻します。DEBUGでも本文・引数値・プロフィール・Token・署名・添付・URL・生のAPIパス・例外本文・例外チェーン・スタックのソース行やローカル変数を記録しません。作品ごとの除外・無効化の専用ログは今回の対象外です。

## 受付から結果通知まで調べる

CloudWatch Logs Insightsで次の3ロググループと対象の時間範囲を選びます。

- `/aws/lambda/<StackName>-command-intake`
- `/aws/lambda/<StackName>-command-worker`
- `/aws/lambda/<StackName>-gatcha-scheduler`

Interaction ID、または定時起動ログのjob_idを指定します。

```text
fields @timestamp, @log, request_id, job_id, message_id, receive_count,
       event, stage, processing_status, intake_status, status, business_status,
       notification_status, retry_scope, reason_code, operation, duration_ms
| filter job_id = "777777777777777777"
| sort @timestamp asc
| limit 200
```

受付の `intake_stage_completed` は `acknowledged` → `receipt_saved` → `queued` の順です。Callbackが既に完了済みなら `newly_acknowledged=false` です。`http_completed` の `http_status=202` と `processing_status=acknowledged` は初回応答の完了を示し、`intake_status` が業務上の受付結果を示します。

- `receipt_failed`: Callback後に履歴保存が失敗。キュー投入は未実行です。履歴自体がない場合もあります。
- `enqueue_unknown`: 履歴保存後にキュー投入を試みたが結果不明。ワーカーの起動と保存履歴を確認します。
- `queued`: SQS投入成功を確認。ワーカーの完了までは保証しません。

強制終了では最後の段階完了ログだけが残る場合があります。`acknowledged` のみ、または `receipt_saved` までの場合は、受付のrequest_idでLambdaのタイムアウトと履歴を確認します。`queued` がないことだけで未投入とは断定しません。段階間のAWS操作とログ出力は一括確定されません。

ワーカーの `record_completed processing_status=processed` はSQSレコード処理の完了です。業務結果は同じjob_idの `execution_state`、`business_result`、`worker_terminal` と保存履歴を確認します。管理操作の反映や公開投稿が完了しても、結果通知が失敗すればNOTIFYINGのまま再試行されます。`retry_scope=notification` は通知だけの再試行で、業務操作を再実行しません。

## 障害を分類する

```text
fields @timestamp, job_id, message_id, receive_count, event, stage, reason_code,
       operation, http_status, discord_code, retry_after_seconds,
       aws_service, aws_operation, aws_error_code, aws_request_id,
       exception_type, stack, remaining_ms
| filter level in ["WARNING", "ERROR"]
| sort @timestamp desc
| limit 200
```

| 理由コード・項目 | 確認する内容 |
| --- | --- |
| discord_rate_limit | Discordの429。retry_after_secondsは取得できた場合のみ記録。待機・再受信は従来のSQS設定に従う |
| discord_read_5xx / read_transport | 読み取り側の5xx・通信障害 |
| discord_write_5xx / discord_transport | 書き込み側の5xx・通信障害。公開投稿は成否不明としてUNKNOWN、結果通知は通知だけを再試行 |
| invalid_read_response / invalid_write_response | 解析できない応答や想定外の形式。http_statusも確認 |
| preparation_budget / write_budget_exceeded | 処理予算超過。stage、duration_ms、remaining_msを確認 |
| guild_busy / job_busy / delivery_in_progress / execution_state_changed | 配信ロック・ジョブリース・状態変更の競合 |
| aws_error / aws_throttled | AWSのエラーコード・サービス・操作・リクエストIDを照合。初期化失敗等では理由よりstageとaws_error_codeも確認 |
| invalid_json / invalid_message / invalid_event | 本文を表示せず、受信形式の失敗段階を確認。検証前はjob_idがなく、message_idまたはrequest_idで追う |

Discordの操作名は `initial_callback`、`source_message_fetch`、`channel_fetch`、`member_fetch`、`attachment_download`、`public_post`、`result_notification` です。4xxでは `invalid_fields` も確認します。任意のエラー説明文・数値でないDiscordコードは出しません。

## UNKNOWN・通知期限切れ・DLQ

1. `business_status=UNKNOWN` または `manual_review=true` を抽出します。`discord_delivery_unknown`、送信中断・リース切れ、送信開始後の保存障害をreason_codeと安全なスタックで区別します。Discord通信層の原因は同じjob_idの `discord_failed` を確認します。
2. 投稿先の実メッセージと配信履歴を照合します。UNKNOWNは自動再送を止めた状態です。投稿の成否を確認する前に履歴をリセットしたり再投入したりしません。既にUNKNOWNのジョブを再受信した場合もERRORで記録します。
3. `event=notification_abandoned` は通知期限切れです。WARNINGの `business_status` で元のSUCCESS／FAILED／EXPIREDを確認します。履歴のresultは `notification_expired` になります。通知できなかったことを業務操作の失敗と扱って再適用しません。
4. DLQ増加時はmessage_id、receive_count、request_id、job_idが取得できるログを検索します。通常キューは最大5回受信でDLQへ移動します。DLQの中身には短命なInteraction Tokenが含まれるため、本文をターミナルやチケットへ出力しません。初期化失敗ではジョブ本文を検証していないためrequest_idと `worker_initialization_failed` から調べます。
5. 権限・設定・通信障害を解消してから、元の実行期限・通知期限と履歴の送信状態を確認し、再投入の可否を判断します。期限を過ぎたジョブは再投入しても業務操作を実行しません。UNKNOWNや通知待ちのジョブを新規操作に置き換える場合も、既存の結果を先に確認します。

```text
fields @timestamp, job_id, message_id, event, reason_code, business_status, manual_review
| filter business_status = "UNKNOWN" or event = "notification_abandoned"
| sort @timestamp desc
| limit 200
```

## 定時起動を調べる

`scheduler_started` と `scheduler_completed` のscheduled_at・queued_countを照合します。`outside_window` は予定時刻より前または300秒超過、`no_targets` は該当する有効タイマーなしです。戻り値の契約は従来どおりで、対象なしの場合もqueuedは0です。

`scheduler_enqueue_failed` は投入結果が不明なジョブのjob_id・guild_id・channel_id・stage・queued_countを記録します。queued_countは失敗対象を含まない、成功を確認できた件数です。後続のワーカーと照合し、結果不明の投入が実際には成功していた可能性も確認します。途中失敗は従来どおり起動全体を失敗させ、同じ予定時刻から同じジョブIDを生成して再試行します。

```text
fields @timestamp, request_id, scheduled_at, event, stage, reason_code,
       queued_count, job_id, guild_id, channel_id, aws_error_code
| filter event in ["scheduler_started", "scheduler_completed", "scheduler_enqueue_failed", "scheduler_failed", "scheduler_invocation_failed"]
| sort @timestamp asc
| limit 200
```

AWS初期化やSchedulerの未処理例外は、診断ログの後、固定文言のRuntimeErrorで呼び出しを失敗させます。Lambdaランタイムに元の例外本文を表示させず、再試行と失敗の扱いは維持します。実環境でのログ到達・検索と、Lambdaタイムアウト／強制終了時の残存ログは、デプロイ後の受入確認で検証してください。
