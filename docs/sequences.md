# Discord 受信から返信までのシーケンス

現在のコードにおける、初回実行の正常系を示します。Slash Command の `/ping` と、Discord の接続確認用 PING は異なる経路を通ります。

| 受信内容 | Interaction の `type` | コマンドデータ | 応答経路 |
| --- | --- | --- | --- |
| Slash Command（`/ping` を含む） | `2` | `data.type: 1` とコマンド名・引数 | Callback による仮応答 → SQS → ワーカーで元の応答を編集 |
| Discord の接続確認用 PING | `1` | コマンドデータは不要 | 受付 Lambda が HTTP 200 と `{"type":1}` を返す |

## 1. Slash Command を受信して SQS メッセージを送信するまで

`/ping`、gatcha の管理コマンド、`/gatcha draw` に共通する受付・仮応答・SQS メッセージ送信の流れです。

```mermaid
sequenceDiagram
    autonumber
    actor User as 利用者
    participant Discord as Discord
    participant API as API Gateway
    participant Intake as 受付 Lambda
    participant Accept as CommandIntakeUseCase
    participant DB as DynamoDB
    participant Queue as GatchaQueue

    rect rgb(240, 247, 255)
        User->>Discord: Slash Command を実行
        Discord->>API: POST /interactions（署名付き、Interaction type=2）
        API->>Intake: API Gateway HTTP API v2 イベント
        Intake->>Intake: raw_body → verify_request → parse_interaction
        Note right of Intake: 元の本文で署名・時刻を検証後、JSON と種別を解析
        Intake->>Intake: dispatch で Application ID・許可サーバー・実行コンテキストを確認
        Intake->>Intake: accept → prepare で CommandMessage を作成
        Note right of Intake: kind=command、version属性なし<br/>階層・引数型を検証し、data.nameを平坦化<br/>末端引数のtypeを削除<br/>操作名を変換し、HistoryIdentity とともに CommandIntakeInput に格納
        Intake->>Accept: execute(CommandIntakeInput)
        Accept->>Discord: POST /api/v10/interactions/id/token/callback<br/>type=5、data.flags=64
        Discord-->>Accept: HTTP 204（仮応答を受付）
        Discord-->>User: 本人向けの処理中表示
        Note over Accept,DB: 初回 Callback の成功後に AWS 依存を解決
        Accept->>DB: receive(HistoryIdentity) で受付履歴を保存
        Note right of DB: SLASH_COMMANDS_HISTORY の QUEUED<br/>Token は履歴に含めない
        Accept->>Queue: SqsJobQueue.enqueue → SendMessage<br/>JSON 本文、DelaySeconds=3
        Queue-->>Accept: 送信受付
        Accept-->>Intake: CommandIntakeOutput（status=queued）
        Note right of Intake: accept は None を返す
        Intake-->>API: HTTP 202、空の本文
        API-->>Discord: HTTP 202、空の本文
    end
```

## 2. SQS メッセージを受信して返信するまで

前節で GatchaQueue に送信されたメッセージの受信から、コマンドの実行・結果通知までの流れと、業務処理の分岐です。図中の DynamoDB は、コマンド履歴・公開投稿履歴・管理対象データの各 Repository の保存先をまとめて表しています。

```mermaid
sequenceDiagram
    autonumber
    actor User as 利用者
    participant Discord as Discord
    participant Queue as GatchaQueue
    participant Mapping as SQS イベントソースマッピング
    participant Worker as ワーカー Lambda
    participant Execute as CommandWorkerUseCase
    participant Strategy as 選択された Strategy
    participant DB as DynamoDB
    participant Delivery as DeliveryService
    participant Notify as ResultNotifier

    rect rgb(246, 250, 242)
        Note over Queue,Worker: GatchaQueueConsumer が SQS をポーリング<br/>BatchSize=1、ReportBatchItemFailures
        Mapping->>Queue: メッセージを受信
        Queue-->>Mapping: SQS メッセージ
        Mapping->>Worker: Records 配列を持つイベントで起動
        Worker->>Worker: runtime.aws → worker_service で依存を組み立て
        Worker->>Worker: eventSource 確認 → JSON 解析 → worker_input
        Note right of Worker: kind・平坦な本文形式・必須の引数辞書を検証<br/>平坦な名前と引数辞書から Command(name, options) と<br/>履歴用 CommandAction を生成
        Worker->>Execute: execute(CommandWorkerInput)
        Execute->>Execute: CommandPlanner.execute → CommandDispatcher.select(name)
        Execute->>Strategy: validate(options, context)
        Strategy-->>Execute: 検証済みの引数
        Note over Execute,Strategy: コマンド名の完全一致で選択<br/>引数・必要な管理権限を検証し、ExecutionPlan を作成<br/>この段階では業務上の外部 I/O を行わない
        Execute->>DB: Execution.read → claim(now)
        DB-->>Execute: 実行リース取得、状態 RUNNING
        Execute->>Execute: 実行期限を確認
        Execute->>Strategy: ExecutionPlan.run → execute(arguments, context, execution)

        alt /ping
            Strategy-->>Execute: PingStrategy が Pong! を返す
        else gatcha の管理コマンド
            opt チャンネル・投稿の確認が必要な操作
                Strategy->>Discord: 対象チャンネル・投稿を取得して確認
                Discord-->>Strategy: 取得Adapterが ChannelInfo・SourceMessage へ変換
            end
            Strategy->>DB: Repository 経由で世代付きの保存・停止
            DB-->>Strategy: 操作の適用結果
            Strategy-->>Execute: 操作結果の案内文
        else /gatcha draw
            Strategy->>Delivery: GatchaDrawStrategy から deliver を呼び出す
            Delivery->>DB: 配信ロック取得、候補・直近履歴の取得
            Delivery->>Discord: 元投稿・投稿者情報・必要な添付を取得
            Discord-->>Delivery: 取得Adapterが SourceMessage・MemberInfo へ変換<br/>OriginalPost の正規化もAdapter内で完了
            Note right of Delivery: 候補を準備し、投稿内容を生成
            Delivery->>DB: 登録元・作品が現在も有効かを再確認
            Delivery->>DB: Execution.sending（RUNNING → SENDING）
            Delivery->>Discord: POST /api/v10/channels/channel_id/messages<br/>Components V2 の公開投稿
            Discord-->>Delivery: 投稿済みメッセージ ID
            Discord-->>User: チャンネルにガチャ結果を公開
            Delivery->>DB: Execution.delivered（SENDING → DELIVERED）<br/>投稿済みメッセージ ID 等を保存
            Delivery->>DB: 配信ロック解放
            Delivery-->>Strategy: 配信処理完了
            Strategy-->>Execute: 戻り値 None
            Execute->>Execute: _finish_delivery で結果リンクを作成
        end

        Execute->>DB: begin_notification<br/>NOTIFYING、通知文、completion_status=SUCCESS を保存
        Note right of DB: /ping・管理操作はコマンド履歴<br/>draw の配信状態は GATCHA_HISTORY
        Execute->>Notify: send(job, execution)
        Notify->>DB: 保存済みの通知文と完了予定状態を取得
        Notify->>Discord: PATCH /api/v10/webhooks/application_id/token/messages/@original<br/>content に結果を設定、allowed_mentions.parse=[]
        Discord-->>Notify: HTTP 200
        Discord-->>User: 本人向けの元の応答を結果に更新
        Notify->>DB: complete_notification（NOTIFYING → SUCCESS）
        Notify-->>Execute: 通知完了
        opt /gatcha draw
            Execute->>DB: 公開投稿履歴の状態をコマンド履歴にも反映
        end
        Execute-->>Worker: CommandWorkerOutput
        Worker-->>Mapping: batchItemFailures=[]
        Mapping->>Queue: 処理済みメッセージを削除
    end
```

初回の仮応答と、最終結果の返信は別の Discord API 呼び出しです。仮応答は Callback API に `type: 5`・`flags: 64` を送り、最終結果は Interaction Token を使って同じ応答を PATCH します。API Gateway への HTTP 202 は、利用者へ結果本文を返す処理ではありません。

`/ping` の最終結果は本人向けの `Pong!` です。`/gatcha draw` はチャンネルへの公開投稿を行い、本人向けにはその投稿へのリンクを返信します。ping の実行では Bot Token・gatcha 設定・メンバー対応表を取得しません。

図は初回実行の成功例です。例外・再受信時は、現在のコードで次のように処理します。

| 条件 | 処理 |
| --- | --- |
| 署名・入力形式・実行先が不正 | 受付で HTTP エラーを返し、SQS へ投入しない |
| 初回 Callback に失敗 | 受付履歴の保存・SQS 投入に進まない |
| 仮応答後の履歴保存・SQS 投入に失敗 | 履歴の状態を保護し、条件を満たす場合は本人向け応答をエラー案内へ編集 |
| コマンド・引数・権限が不正 | ワーカーで失敗結果を記録し、本人向け応答を編集 |
| 実行期限切れ | 業務処理を行わず、可能なら本人へ期限切れを通知 |
| 履歴が完了済み | 操作・公開投稿・通知を繰り返さない |
| 履歴が NOTIFYING | Strategy の操作を再実行せず、保存済み結果の通知だけを再試行 |
| 公開投稿の送信結果が不明 | UNKNOWN として公開投稿の自動再送を止める |
| 一時障害や SQS 本文の形式不正 | 対象の SQS messageId を batchItemFailures に返す |

## 3. Discord の接続確認用 PING を受信して返答するまで

ここでの PING は、Discord が Interactions Endpoint の接続確認として送る `type: 1` のリクエストです。Slash Command の `/ping` は第1節・第2節の非同期経路を通ります。

```mermaid
sequenceDiagram
    autonumber
    participant Discord as Discord
    participant API as API Gateway
    participant Intake as command_intake_handler
    participant Router as interactions.dispatch

    Discord->>API: POST /interactions<br/>署名付き本文、Interaction type=1
    API->>Intake: API Gateway HTTP API v2 イベント
    Intake->>Intake: HTTP イベント構造と POST /interactions を確認
    Intake->>Intake: raw_body で本文バイト列を復元
    Intake->>Intake: verify_request で署名・署名タイムスタンプを検証
    Intake->>Intake: parse_interaction で JSON・InteractionType を検証
    Intake->>Intake: interaction_dependencies を構築（外部 I/O なし）
    Intake->>Router: dispatch(interaction, CONFIG, dependencies)
    Router->>Router: InteractionType.PING と判定
    Note right of Router: Application ID・サーバー・member の確認より前に返す<br/>リクエスト自身のサーバー情報や Token は不要
    Router-->>Intake: type=1 の PONG オブジェクト
    Intake->>Intake: http_response で HTTP 200 の JSON 応答を作成
    Intake->>Intake: 処理結果・処理時間をログへ記録
    Intake-->>API: HTTP 200、本文は type=1 の JSON
    API-->>Discord: HTTP 200、本文は {"type":1}
    Note over Intake,Router: SQS 投入・DynamoDB アクセス・Discord Callback API 呼び出しは行わない<br/>現在のこの経路では DiscordPingUseCase は呼ばれない
```

接続確認用 PING にも、HTTP 経路・署名・署名タイムスタンプ・JSON の検証は適用します。不正な場合は PONG を返さず、受付ハンドラーが該当する HTTP エラーへ変換します。受付 Lambda の設定読み込み・公開鍵生成は、通常どおりモジュールの初期化時に行われます。

## 参照先

- [受付ハンドラー](../lambda/adapters/inbound/command_intake_handler.py)
- [Interaction の解析・振り分け](../lambda/adapters/inbound/discord/interactions.py)
- [受付アダプター](../lambda/adapters/inbound/discord/intake.py)
- [受付 UseCase](../lambda/application/usecases/command_intake_usecase.py)
- [SQS 送信アダプター](../lambda/adapters/outbound/sqs/job_queue.py)
- [ワーカーハンドラー](../lambda/adapters/inbound/command_worker_handler.py)
- [SQS 入力の変換](../lambda/adapters/inbound/sqs/worker_input.py)
- [ワーカー UseCase](../lambda/application/usecases/command_worker_usecase.py)
- [実行計画の作成](../lambda/application/services/command_planner.py)
- [公開配信](../lambda/application/services/delivery_service.py)
- [結果通知](../lambda/application/services/result_notifier.py)
- [SQS メッセージ仕様](message.md)
