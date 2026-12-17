# 障害ログと調査手順

各モジュールで `logging.getLogger(__name__)` を取得し、標準の `info`・`warning`・`error`・`exception`・`log` を直接呼び出します。追加情報は出力箇所で `extra` に指定します。独自の出力ラッパーやログ用コンテキスト、全ログへのジョブIDの自動付与は行いません。ワーカーの実行直前には、Tokenを伏せた検証済みSQS本文を記録します。

```python
LOGGER = logging.getLogger(__name__)

try:
    queue.enqueue(job)  # Scheduler用
except Exception:
    LOGGER.exception("Scheduled command enqueue failed")
    raise
```

`exception` は短い説明と例外本文・トレースバックをERRORで記録します。WARNINGなど別のレベルで例外を記録する場合は `exc_info=True` を使います。例外が存在しないUNKNOWNや通知期限切れでは、説明と必要な追加情報だけを出します。

Discord通信では、例外本文・原因チェーン・例外の注記にTokenや署名付きURLが含まれる可能性があります。通信Adapterは例外を安全なコピーへ変換し、既知の固定理由と発生位置を記録します。元の例外型は `exception_type`、原因側の型は安全な例外チェーンで確認できます。安全化した例外を上位へ送出するため、通知・ワーカー・Lambdaランタイムで再度記録しても元の本文や注記は出ません。Bot TokenはSSM取得時とBot認証の通信前に形式を検証し、改行・空白・非ASCIIなどを含む値は `invalid_bot_token` として拒否します。Webhookだけを使う受付・通知ではBot Tokenを要求しません。

Discordの `discord_code` は整数だけ、`retry_after_seconds` は0〜86400の有限な数値だけを記録します。これらの項目へ応答本文の任意文字列やオブジェクトをコピーしません。その他の箇所は通常の例外本文・トレースバックを記録します。受信イベント・Token・投稿本文・添付・APIパスをログの追加情報へ一括で渡すことはしません。

## Lambdaの出力設定

3つのLambdaに `LoggingConfig.LogFormat: JSON` と `ApplicationLogLevel: INFO` を設定します。JSONへの整形と時刻・レベル・LambdaのrequestIdの付与はLambda標準機能に任せます。アプリケーション側でLoggerのレベル設定やJSON文字列化を行いません。詳細調査でレベルを変える場合はCloudFormationの `ApplicationLogLevel` を変更します。独自の `LOG_LEVEL` 環境変数は使用しません。

CloudWatchでは `message` が短い説明、`errorType`・`errorMessage`・`stackTrace` が例外の詳細です。`extra` の項目もJSONへ追加されます。[AWSのPythonログ仕様](https://docs.aws.amazon.com/lambda/latest/dg/python-logging.html)

| レベル | 主な用途 |
| --- | --- |
| INFO | SQS本文の確認、受付・HTTP・SQSバッチ・結果通知・定時投入の完了、自動投稿の確定した業務結果、想定内のコマンド拒否 |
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
       operation, http_status, discord_code, exception_type, intake_status, business_status, reason,
       retry_required, queued_count
| filter level in ["WARNING", "ERROR"]
| sort @timestamp desc
| limit 200
```

`requestId` はLambdaが付与する1回の呼び出しのIDです。必要に応じてその値で絞り込み、同じ呼び出しの完了ログやランタイムログを確認します。別Lambdaへのジョブ追跡には使用しません。

### 実行するSQS本文を確認する

ワーカーロググループ `/aws/lambda/<StackName>-command-worker` で次を検索します。

```text
fields @timestamp, requestId, sqs_message_id, sqs_body
| filter message = "SQS message execution started"
| sort @timestamp desc
| limit 200
```

`sqs_body` はJSONオブジェクトで、コマンドの `kind`・`id`・各ID・ロール・時刻・`data.name`・`data.options`・`target_id` など、検証済みの本文を確認できます。`token` は `[REDACTED]` に置き換え、同じTokenが他の文字列に含まれる場合も伏せます。実際の実行には元のTokenと引数を渡します。`kind=scheduled` の自動投稿も本文を記録します。

ジョブを絞る場合は `filter sqs_body.id = "<ジョブID>"`、SQSメッセージを絞る場合は `filter sqs_message_id = "<SQSメッセージID>"` を追加します。再試行・重複受信でも実行直前に記録するため、このログの件数は業務操作の実行回数や成功件数を表しません。不正な本文は出力せず、既存の例外ログと部分失敗応答で扱います。ワーカー初期化前の失敗・強制終了では本文ログが残らない場合があります。この変更以前のログから本文を復元することはできません。

| 説明・追加情報 | 確認する内容 |
| --- | --- |
| SQS message execution started | 検証済み本文のsqs_bodyと、SQSのsqs_message_idを確認。業務結果は後続ログ・履歴で確認 |
| Command receipt could not be saved / intake_status=receipt_failed | Callback後の履歴保存失敗。コマンド実行は未開始。履歴自体がない場合もある |
| Command execution requires manual review / Command remains incomplete; manual recovery is required | HTTP内で回復できない障害。interaction_idと履歴を照合し、操作を自動再適用しない |
| Command worker initialization failed | AWSクライアント・依存生成・設定の失敗。例外本文のAWSコードやトレースを確認 |
| Command processing will be retried | 例外本文のdiscord_rate_limit、preparation_budget、guild_busyなどから原因を確認 |
| Command record processing failed | 不正JSON・形式不正・その他の例外。トレースで発生箇所を確認。該当レコードはSQSで再試行される |
| Discord request failed / Discord write result is unknown | operation・http_status・discord_code・例外本文を確認。429では取得できる場合にretry_after_secondsも記録 |
| Scheduled command enqueue failed | scheduled_at・queued_count・channel_idを確認。queued_countは失敗対象を含まない投入成功確認数 |
| Scheduled command processing ended | 自動投稿1件の保存済みbusiness_status・reasonと、今回の処理に再試行が必要かを示すretry_requiredを確認 |
| Scheduled command outcome could not be read / outcome is unavailable | 状態の読み取りに失敗、または履歴が存在しない。成功を推測せず保存履歴を別途確認。観測の失敗は元の処理結果・再試行判断を変更しない |

Discordのoperationは `initial_callback`、`source_message_fetch`、`channel_fetch`、`member_fetch`、`attachment_download`、`public_post`、`result_notification` です。手動抽選の作品返信は `result_notification`、自動投稿の新規送信は `public_post` です。HTTPの202やSQSのバッチ完了ログは、業務操作の成功を保証しません。業務結果はコマンド履歴・配信履歴と、自動投稿では次のログも確認します。

```text
fields @timestamp, requestId, business_status, reason, retry_required
| filter message = "Scheduled command processing ended"
| sort @timestamp desc
| limit 200
```

自動投稿は各処理の終了時に、保存済みの `SUCCESS`・`FAILED`・`SKIPPED`・`EXPIRED`・`UNKNOWN`・`RETRY` などを記録します。`SUCCESS` で保存済み理由がない場合は `completed`、再試行時に保存済み理由がない場合は `retry_requested` を記録します。`retry_required=true` はこの受信を部分失敗として返す経路です。他の実行が処理中の場合は、その保存済みの `RUNNING`・`SENDING` などを保ち、ログのために `RETRY` へ書き換えません。重複受信では保存済み結果を再度記録し、業務操作を再実行しません。結果ログ用の読み取りに失敗しても、元の成功・失敗や再試行は変えません。

定時起動の完了ログは `queued_count` と `result` を記録します。`outside_window` は実行窓外、`no_targets` は該当タイマーなしです。途中失敗は例外を再送出し、従来どおり起動全体を再試行します。

## UNKNOWN・通知期限切れ・DLQ

1. `business_status=UNKNOWN` のERRORは公開投稿の成否不明です。説明・例外トレース・Discordの実メッセージ・配信履歴を照合します。送信中のリース切れでは例外がないため説明とreasonを確認します。UNKNOWNを機械的にリセットして再送しません。
2. `Result notification expired; notification will not be retried` はWARNINGです。business_statusは元のSUCCESS／FAILED／EXPIREDで、履歴のresultはnotification_expiredです。通知期限切れを理由に業務操作を再適用しません。
3. `Result notification ...` の再試行ログは保存済み結果の通知だけを再試行する経路です。既に反映した管理操作や公開投稿は繰り返しません。
4. DLQ増加時は発生時間帯のワーカーのWARNING／ERRORと保存履歴を確認します。通常キューは最大5回受信でDLQへ移動します。権限・設定・通信障害を解消してから、元の実行期限・通知期限・送信状態を確認し、再投入の可否を判断します。
5. 完了ログがない場合はLambdaのタイムアウト・強制終了も確認します。細かな段階ログはないため、履歴と実投稿を併せて確認します。

実環境のJSON形式とCloudWatch検索はデプロイ後に確認してください。ローカルテストは標準LogRecordの説明・extra・例外情報と、既存の復旧動作を確認します。

## HTTPコマンドの未完了履歴と手動復旧

新規HTTPコマンドにはSQS再配送・DLQ回収がありません。HTTP 202は処理結果の成功を保証しません。受付ログで次を検索し、Lambdaのタイムアウト・REPORT・実際のDiscord返信と照合します。HandleCommandUseCaseは任意の例外本文を出さずexception_typeを記録します。

```text
fields @timestamp, requestId, message, interaction_id, attempt, exception_type
| filter message like /manual review|manual recovery|retry window/ or @message like /Task timed out|Status: timeout/
| sort @timestamp desc
```

1. `SLASH_COMMANDS_HISTORY|<実行Guild ID>`をQueryし、対象時刻・Interaction IDの履歴を確認します。QUEUED/RETRY/NOTIFYING、リース期限を過ぎたRUNNING/SENDING、UNKNOWNを調査対象にします。完了ログのない呼び出しは履歴がない場合もあります。定期的な自動検出ジョブは今回追加しません。
2. drawは対応するGATCHA_HISTORYも確認します。実行中リース（80秒）が残る処理に介入せず、Discordの実返信、作品・設定のrevisionと履歴を突き合わせます。RUNNING中断では管理操作の反映済み／未反映が分からないため、単にリース切れを理由に再適用しません。UNKNOWNやSENDINGの状態を機械的にRETRYへ戻しません。
3. 同じInteractionを安全に再開できるのは、元入力・返信Tokenを安全に保持しており、期限内で、履歴から再開可能と確認できる場合です。共通のCommandExecutionUseCaseを通し、NOTIFYINGは保存本文の通知だけ、DELIVEREDは確定だけを行います。既存SQSメッセージは同じID・期限・本文で扱い、IDを変更して再投入しません。HTTP再送は回復手段として保証されません。
4. Tokenは履歴に保存しないため、終了済みHTTP呼び出しのTokenを履歴から復元できません。Tokenがない／通知期限切れなら同じ返信の再編集はできません。管理者が実状態を確認し、必要な未反映操作だけを新しいコマンドで実行します。通知だけの失敗で業務操作をやり直しません。
5. UNKNOWNは実状態と保存履歴を手動で調査し、成否を確認してから個別に扱います。調査中は履歴の削除・初期化を避けます。手動調査での履歴更新・コマンド再実行は運用者の判断とし、本PRから実行しません。

cold/warmの初回Callbackと最終表示の計測は、[導入手順](command-execution.md#既存環境への段階的な導入)を参照してください。
