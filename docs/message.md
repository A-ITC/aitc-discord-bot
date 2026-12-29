# SQS メッセージ仕様

新規の利用者コマンドは受付Lambda内で実行します。`GatchaQueue` は自動投稿と、切替前に投入されたcommandの互換処理に使用します。この文書は、リポジトリのコードと CloudFormation 定義に基づく送受信の契約です。

受け付ける本文は、`kind` が `"command"`、`"scheduled"`（ガチャ）、`"announcement"`（月替わり・周年）のいずれかのJSONオブジェクトです。`kind` で種別を判定し、それぞれの本文形式を検証します。

本文の定義・検証・JSON変換は、`application/messages/` の不変クラス `CommandMessage`、`ScheduledMessage`、`AnnouncementMessage` に集約します。各クラスの `from_mapping()` で受信した本文を検証し、`to_json()` でSQSへ送るJSON文字列を生成します。

HTTP受付の抽出・階層の平坦化と、SQSのキューURL・遅延・送信APIは各アダプターが担当します。ワーカーは共通の厳密なJSON解析で`kind`を判定して各クラスへ渡し、実行サービスには従来どおり検証済みの辞書を渡します。通常コマンドのHTTP受付でも同じ`CommandMessage`を使用し、SQSを通さず実行する経路を維持します。

## 1. 送受信の経路

```mermaid
flowchart LR
    Discord[Discord Interaction] --> API[API Gateway]
    API --> Intake[受付 Lambda]
    Intake -->|直接実行| Result[Discord 結果通知・公開投稿]
    Legacy[切替前のcommand] -.-> Queue[GatchaQueue]
    EventBridge[EventBridge Scheduler] --> Scheduler[定時起動 Lambda]
    Scheduler -->|scheduled / announcement| Queue
    Queue -->|イベントソースマッピング| Worker[コマンド処理 Lambda]
    Worker --> History[DynamoDB 実行履歴]
    Worker --> Result[Discord 結果通知・公開投稿]
    Queue -.->|繰り返し処理に失敗| DLQ[GatchaDeadLetterQueue]
```

SQS から見た送信元・受信先は次のとおりです。`<StackName>` はアプリスタック名を表します。

| 役割 | Lambda 物理名 | メッセージ種別・処理 |
| --- | --- | --- |
| 旧送信元 | `<StackName>-command-intake` | issue #29以前の残存commandのみ。現在の受付は送信しない |
| 送信元 | `<StackName>-gatcha-scheduler` | ガチャは `scheduled`、月替わり・周年は `announcement` を送信 |
| 受信先 | `<StackName>-command-worker` | 3種別を受信し、コマンド実行または自動投稿を処理 |

### コマンドの互換受信

受付は平坦なコマンド入力を `adapters/inbound/discord/command_input.py` で生成し、SQSを通さず共通実行DTOへ変換します。ワーカーも同じ変換を再利用し、切替前の `kind=command` を受信できます。以下のcommand形式は維持します。接続確認PINGはAWSを使わず即時PONGを返します。

### 自動投稿の送信タイミング

EventBridge Scheduler は JST の毎正時に定時起動 Lambda を呼びます。入力は `scheduled_time` を持つイベントで、この時刻の文字列は定時起動 Lambda で解析します。SQS 本文には、以下で定義する数値の時刻を格納します。

定時起動 Lambda は、許可済みサーバーの有効なタイマーから、曜日・時刻が一致する投稿先ごとに 1 件を送ります。起動時刻が予定時刻より前、または予定時刻から 300 秒を超えている場合は投入しません。

月替わり・周年用のスケジュールは `scheduled_time` と `announcement`（`monthly` または `anniversary`）を渡します。定時起動Lambdaは同じ実行窓で `AnnouncementMessage` を1件送信します。本文は `kind`、`guild_id`、`channel_id`、`scheduled_at`（予定時刻のepoch秒）、`type`（`JAN`〜`DEC` または `ANNUAL`）です。ワーカーは検証済みの値からジョブIDと予定時刻から300秒の期限を生成します。

## 2. SQS の設定と送信 API

| 項目 | 現在の設定 |
| --- | --- |
| 通常キュー | stateful スタックの `GatchaQueue`。FIFO の指定なし |
| キュー URL | stateful スタックの出力 `GatchaQueueUrl` → アプリのパラメーター → 環境変数 `GATCHA_QUEUE_URL` |
| 受信元 ARN | アプリの `GatchaQueueArn` を `GatchaQueueConsumer.EventSourceArn` に指定 |
| Lambda への連携 | `GatchaQueueConsumer`（`AWS::Lambda::EventSourceMapping`）が `GatchaWorkerFunction` を起動 |
| バッチサイズ | `BatchSize: 1` |
| 部分失敗応答 | `FunctionResponseTypes: [ReportBatchItemFailures]` |
| 可視性タイムアウト | `VisibilityTimeout: 90` 秒 |
| 通常キューの保持期間 | `MessageRetentionPeriod: 900` 秒（15 分） |
| DLQ | `GatchaDeadLetterQueue` |
| DLQ への移動設定 | `RedrivePolicy.maxReceiveCount: 5` |
| DLQ の保持期間 | `MessageRetentionPeriod: 1209600` 秒（14 日） |
| 保存時の暗号化 | 通常キュー・DLQ とも `SqsManagedSseEnabled: true` |

キューの物理名はテンプレートで固定していません。実際の送信には出力されたキュー URL を使います。

送信アダプター `SqsJobQueue` が指定する API パラメーターは次のとおりです。

| `SendMessage` のパラメーター | 内容 |
| --- | --- |
| `QueueUrl` | `GATCHA_QUEUE_URL` |
| `MessageBody` | 本文オブジェクトを `json.dumps()` した JSON 文字列 |
| `DelaySeconds` | `command` は `3`。`scheduled` と `announcement` は指定しない |
| `MessageAttributes` | アプリ独自の SQS メッセージ属性は設定しない |

以下の `kind`・`id` などはすべて **`MessageBody` 内の JSON 属性**です。SQS 独自のメッセージ属性やメタデータとは区別します。遅延を指定しない場合も、Lambda の実行開始時刻を保証するものではありません。

## 3. 本文に共通する属性

`command` とガチャの `scheduled` に共通する属性です。ID は JSON の文字列、時刻は JSON の整数で送ります。

| 属性 | 型 | `command` | `scheduled` |
| --- | --- | --- | --- |
| `kind` | string | `"command"` | `"scheduled"` |
| `id` | string | Discord の Interaction ID | 投稿先サーバーと予定時刻から生成するジョブ ID |
| `guild_id` | string | コマンドを実行したサーバー ID | 投稿先サーバー ID |
| `channel_id` | string | コマンドを実行したチャンネル ID | 投稿先チャンネル ID |
| `timestamp` | integer | Interaction ID から復元した生成時刻。epoch ミリ秒 | 投稿予定時刻。epoch ミリ秒 |
| `created_at` | integer | 受付時刻。epoch 秒 | 投稿予定時刻。epoch 秒 |
| `deadline` | integer | 実処理の期限。epoch 秒 | 実処理の期限。epoch 秒 |

`timestamp` だけがミリ秒で、`created_at`・`deadline` は秒です。epoch 値自体に JST の時差を加算しません。自動投稿の曜日・時刻の照合では、予定時刻を JST に変換します。

本文のトップレベルは、種別ごとに定義した属性だけを許可します。必須属性の欠落・未定義属性の追加・整数属性への `true` / `false` の指定は拒否します。

## 4. 利用者コマンド：`kind: "command"`

### 固有の属性

共通属性に、次の 4 属性を加えます。

| 属性 | 型 | 内容 |
| --- | --- | --- |
| `application_id` | string | 元の応答の編集に使う Discord Application ID |
| `token` | string | Interaction Token。Bot Token ではない |
| `roles` | array of string | 実行時のメンバーロール ID 一覧。管理権限の判定に使用 |
| `data` | object | Discord のコマンド種別・平坦化した名前・必須の末端引数辞書・対象投稿 ID |

`source_guild_id`・`action`・`args` は、コマンドの SQS 本文には含めません。登録元はワーカーの設定から取得し、内部実行用の `action`・`args` は引数検証の過程で作成します。元の Interaction 全体や `resolved`、投稿本文、ユーザープロフィールもコピーしません。

期限は送信側で次のように設定します。

```text
timestamp = (int(id) >> 22) + 1420070400000
deadline = min(created_at + 840, timestamp // 1000 + 840)
```

実処理の期限と、結果通知だけの再試行期限は別です。通知期限はワーカー側で `min(created_at + 890, timestamp // 1000 + 890)` として計算し、追加の本文属性にはしません。

### `/ping` の本文例

以下の ID・Token は説明用の値です。時刻は 2026-12-12 00:00:00 UTC を使用しています。

```json
{
  "kind": "command",
  "id": "1581098257612800001",
  "timestamp": 1797033600000,
  "guild_id": "222222222222222222",
  "channel_id": "333333333333333333",
  "application_id": "111111111111111111",
  "token": "example-interaction-token",
  "roles": [],
  "created_at": 1797033600,
  "deadline": 1797034440,
  "data": {
    "type": 1,
    "name": "ping",
    "options": {}
  }
}
```

### `data` と `options`

| 属性 | 必須 | 内容 |
| --- | --- | --- |
| `data.type` | 必須 | ApplicationCommandType。`1` は Slash Command、`3` はメッセージメニュー |
| `data.name` | 必須 | Slash Command はコマンド・グループ・サブコマンド名を空白で連結。メッセージメニューは登録名全体 |
| `data.options` | 必須 | 末端引数の名前をキー、入力値を値にした辞書。引数がなければ空辞書 `{}` |
| `data.target_id` | メッセージメニューで使用 | 選択された投稿の ID |
| `data.options` のキー | 引数ごと | 空白を含まない1〜32文字の引数名。最大25件 |
| `data.options` の値 | 引数ごと | 入力値。string、integer、有限の number、boolean のいずれか |

`data.type` は残し、引数の `type` と子の `options` は SQS 本文に含めません。Application Command の `type: 2`（ユーザーメニュー）は共通形式では受理しますが、現在のワーカーでは未対応コマンドとして失敗結果を通知します。

受付は Discord 入力の `options[].type` を CommandOptionType として検証します。`1` はサブコマンド、`2` はグループで、同じ階層では一つの経路だけを選べます。有効な経路はコマンド単体、コマンド → サブコマンド、コマンド → グループ → サブコマンドです。Slash Command の各名前は空白を含まない1〜32文字、連結後は最大98文字です。

末端引数では、文字列・ユーザーID・チャンネルID・ロールID・メンション対象ID・添付IDは文字列、整数は integer、真偽値は boolean、数値は integer または有限の number であることを受付で確認してから型タグを削除します。文字列や真偽値を整数へ暗黙変換しません。`0`・`false`・空文字列もそのまま保持します。重複する引数名、値の欠落、不正な階層は受付で拒否します。

受付は検証した末端引数を辞書へ変換し、引数なし・メッセージメニューでも `options: {}` を必ず送ります。Discord 入力では `options` の省略を許容しますが、SQS 本文では必須です。

ワーカーは平坦な JSON の形式を検証し、必須引数、未対応の引数名、値の業務上の型・範囲、権限は各 Strategy が検証します。`options` の欠落・旧配列形式・null、型タグのある引数、入れ子の引数、重複 JSON キー、未定義の属性は受理しません。旧形式との互換変換は行いません。

### `/gatcha timer remove` の本文例

次は `/gatcha timer remove guild:222222222222222223` の例です。ID・Token・ロールは説明用の値で、実際の管理操作では実行サーバーと `roles` が管理権限の条件を満たす必要があります。トップレベルの `guild_id` は実行サーバー、引数の `guild` は停止対象サーバーです。

```json
{
  "kind": "command",
  "id": "1581098257612800001",
  "timestamp": 1797033600000,
  "guild_id": "222222222222222222",
  "channel_id": "333333333333333333",
  "application_id": "111111111111111111",
  "token": "example-interaction-token",
  "roles": ["555555555555555555"],
  "created_at": 1797033600,
  "deadline": 1797034440,
  "data": {
    "type": 1,
    "name": "gatcha timer remove",
    "options": {
      "guild": "222222222222222223"
    }
  }
}
```

### `/gatcha timer config` の `data` 例

```json
{
  "type": 1,
  "name": "gatcha timer config",
  "options": {
    "guild": "222222222222222223",
    "channel": "333333333333333333",
    "day": "MON",
    "hour": 9,
    "server": "aitc"
  }
}
```

SQS の時点で末端引数を辞書にします。ワーカーは検証済みの辞書を使い、Domain の `Command` を次の形で生成します。このオブジェクトはワーカー内部の入力です。

```json
{
  "name": "gatcha timer config",
  "options": {
    "guild": "222222222222222223",
    "channel": "333333333333333333",
    "day": "MON",
    "hour": 9,
    "server": "aitc"
  }
}
```

Dispatcher は `name` の完全一致で `GatchaTimerConfigStrategy` を選びます。グループごとに SQS へ再投入することはありません。曜日・時刻を業務用の `slots` に変換するのも、この Strategy の責務です。

### メッセージメニューの `data` 例

```json
{
  "type": 3,
  "name": "gatcha register",
  "target_id": "444444444444444444",
  "options": {}
}
```

SQS 本文では `target_id` を維持し、`options` は空辞書にします。ワーカーの入力変換で `target_id` を内部コマンドの `options["message_id"]` に移し、`name="gatcha register"` の Strategy へ渡します。メッセージメニュー由来という情報も実行コンテキストに渡し、Slash Command から同じ操作を呼び出すことは拒否します。`gatcha remove` も同じ形式です。

## 5. 自動投稿：`kind: "scheduled"`

### 固有の属性

共通属性に、次の 3 属性を加えます。

| 属性 | 型 | 内容 |
| --- | --- | --- |
| `source_guild_id` | string | タイマーに保存されている作品の登録元サーバー ID |
| `action` | object | `{"command":"gatcha","sub_command":"auto"}` 固定 |
| `timer_version` | string | 投入時点のタイマー設定の世代。配信時の設定照合に使用 |

`id`・時刻・期限は、送信側で次のように生成します。`scheduled_at` は投稿予定時刻の epoch 秒です。

```text
id = sha256(f"{guild_id}#{scheduled_at}".encode()).hexdigest()[:24]
timestamp = scheduled_at * 1000
created_at = scheduled_at
deadline = scheduled_at + 300
```

同じ投稿先と予定時刻からは同じ `id` を生成します。送信後にタイマーが停止・変更された場合は、ワーカーが現在の設定世代・投稿先・登録元を確認し、古い設定の投稿をスキップします。

### 本文例

```json
{
  "kind": "scheduled",
  "id": "00b331c10729108b9a236b2e",
  "timestamp": 1797033600000,
  "guild_id": "222222222222222222",
  "channel_id": "333333333333333333",
  "source_guild_id": "222222222222222222",
  "created_at": 1797033600,
  "deadline": 1797033900,
  "action": {
    "command": "gatcha",
    "sub_command": "auto"
  },
  "timer_version": "1580000000000000000"
}
```

自動投稿には `token`・`application_id`・`roles`・`data`・`args` を含めません。これらを追加すると受信時の形式検証で拒否します。自動投稿は本人向けの応答を編集せず、配信処理と履歴更新を行います。

## 6. ワーカーが受け取る SQS イベント

送信時の `MessageBody` は、Lambda イベントでは `Records[].body` という JSON **文字列**になります。ハンドラーはこれを解析し、`kind` に応じたデコーダーへ渡します。

| イベントの属性 | 用途 |
| --- | --- |
| `Records` | 受信レコードの配列 |
| `Records[].eventSource` | `"aws:sqs"` であることを確認 |
| `Records[].messageId` | SQS のメッセージ ID。処理ログと部分失敗応答に使用 |
| `Records[].body` | この文書で定義した本文を JSON 文字列として格納 |

SQS の `messageId` と本文の `id` は別の識別子です。前者は SQS レコードの識別に、後者はコマンド・自動投稿の実行履歴と重複実行防止に使用します。SQS の送信時刻や受信回数などのメタデータで、本文の時刻・期限を置き換える処理はありません。

## 7. 失敗・再試行・DLQ

| 状況 | ワーカーの扱い |
| --- | --- |
| JSON 不正、重複 JSON キー、非有限値、本文の種別・必須属性・共通形式の不正 | 当該 SQS レコードを部分失敗として返す |
| 未対応コマンド、業務引数・権限の不正 | コマンドの失敗履歴と元の返信への通知を処理（Slash Commandは公開）。通知まで完了すれば SQS 上は処理済み |
| 一時的な外部障害、実行権の競合など | 例外を呼び出し元へ伝え、当該 SQS レコードを部分失敗として返す |
| 結果通知だけの一時障害 | 保存済み結果の通知を再試行し、業務操作を繰り返さない |
| 処理期限切れ | 実処理を行わず期限切れを記録。利用者コマンドは可能なら元の返信に通知 |
| 公開投稿の送信結果が不明 | 実行履歴を `UNKNOWN` とし、公開投稿の自動再送を止める |

部分失敗応答では、本文の `id` ではなく SQS の `messageId` を返します。

```json
{
  "batchItemFailures": [
    {"itemIdentifier": "sqs-message-id-example"}
  ]
}
```

再受信時は履歴とリースを確認し、完了済みの操作や公開投稿を重複実行しないようにします。SQS の再受信自体が発生しないという保証ではありません。繰り返し失敗するレコードはキューの RedrivePolicy の対象となります。DLQ を自動処理する別の Lambda は、現在のテンプレートには定義していません。

本文の `deadline` はアプリケーションの実行期限で、SQS の保持期間とは別です。期限に達した瞬間に SQS がメッセージを削除する設定ではありません。

## 8. 保存とログの境界

`token` は本文に含めてワーカーへ渡しますが、DynamoDB 履歴やログには保存しません。Bot Token は本文に含めず、必要な業務操作でのみ別途取得します。ワーカーは本文の検証後・実行直前に、Tokenを `[REDACTED]` へ置き換えた本文をINFOログの `sqs_body` に保存します。コマンド名・引数値・ロール一覧や自動投稿の設定を確認できます。元のDiscordイベント・プロフィール・投稿本文はSQS本文に含めません。[ログの検索方法](diagnostics.md#実行するsqs本文を確認する)

ワーカーのレコードログには SQS の `messageId`、処理結果、例外の型を記録します。履歴の属性と状態遷移は [データ設計](data-tables.md)、共通実行管理と通知は [コマンド実行仕様](command-execution.md) を参照してください。

## 9. 実装の参照先

パスはリポジトリのルートを基準にしています。

| 参照先 | 内容 |
| --- | --- |
| [stateful.template.yaml](../stateful.template.yaml) | 通常キュー・DLQ・保持期間・RedrivePolicy |
| [template.yaml](../template.yaml) | Lambda・キューのイベントソースマッピング・Scheduler |
| [command_message.py](../lambda/application/messages/command_message.py) | 通常コマンドの属性・生成・検証・辞書／JSON変換 |
| [scheduled_message.py](../lambda/application/messages/scheduled_message.py) | 自動投稿の属性・ID・時刻の生成・検証・辞書／JSON変換 |
| [json_body.py](../lambda/application/messages/json_body.py) | HTTP・SQS共通の重複キー・非有限値を拒否するJSON解析 |
| [command_request.py](../lambda/application/dto/command_request.py) | 実行処理に渡すコマンド要求と辞書の型 |
| [discord_slash_command_usecase_dto.py](../lambda/application/dto/discord_slash_command_usecase_dto.py) | APPLICATION_COMMANDの入力と実行結果 |
| [command_scheduler_usecase_dto.py](../lambda/application/dto/command_scheduler_usecase_dto.py) | 定時起動の入力日時と投入結果 |
| [command_execution_dto.py](../lambda/application/dto/command_execution_dto.py) | ワーカー入力・内部実行データの型 |
| [discord_slash_command_usecase.py](../lambda/application/usecases/discord_slash_command_usecase.py) | 受付から仮応答・履歴保存・実行・再試行・最終返信までの管理 |
| [command_scheduler_usecase.py](../lambda/application/usecases/command_scheduler_usecase.py) | 対象タイマーの選択と自動投稿メッセージの投入 |
| [job_queue.py](../lambda/adapters/outbound/sqs/job_queue.py) | メッセージのJSON本文を使ったSendMessageの呼び出し |
| [composition.py](../lambda/composition.py) | 送信元ごとの依存生成と送信遅延の指定 |
| [messages.py](../lambda/adapters/inbound/sqs/messages.py) | コマンド本文の組み立て・平坦な受信形式の検証 |
| [discord_id.py](../lambda/domain/value_objects/discord_id.py) | ID の形式検証と Interaction ID からの生成時刻の抽出 |
| [scheduled_message.py](../lambda/adapters/inbound/sqs/scheduled_message.py) | 自動投稿メッセージの検証をクラスへ委譲する互換窓口 |
| [worker_input.py](../lambda/adapters/inbound/sqs/worker_input.py) | メッセージ種別の選択とワーカー入力への変換 |
| [command_mapper.py](../lambda/adapters/inbound/discord/command_mapper.py) | 受付での階層・型検証と平坦化、ワーカーでの Domain の name・options への変換 |
| [command_worker_handler.py](../lambda/adapters/inbound/command_worker_handler.py) | SQS イベントの受信と部分失敗応答 |
