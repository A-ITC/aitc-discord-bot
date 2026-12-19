# コマンド実行のシーケンス

## 受付から最終返信まで

`/mail` 以外のSlash Commandとメッセージメニューは、次の共通実行処理で受付から最終返信までを同じ受付Lambda呼び出しで処理します。mailの専用経路は後述の「mailコマンドのシーケンス」を参照してください。

```mermaid
sequenceDiagram
    participant D as Discord
    participant H as 受付Lambda
    participant U as CommandExecutionUseCase
    participant DB as DynamoDB
    participant E as CommandExecutor
    participant S as Strategy・配信・通知
    D->>H: 署名付きPOST /interactions
    H->>H: 署名・実行元・共通形式を検証
    H->>H: command_inputで平坦化・DTO生成
    H->>U: execute
    U->>D: Callback type=5（Slashは公開、メニューは本人限定）
    D-->>U: 仮応答完了
    U->>DB: 遅延解決してreceive（条件付き、重複は維持）
    U->>E: 共通実行DTO
    E->>E: CommandPlannerでStrategyの引数・権限を検証
    E->>DB: 現在状態の確認・claim
    alt 実行可能
        E->>S: Strategy.execute
        S->>DB: 操作・結果の保存
        S->>D: 元の返信をPATCH
        S->>DB: 結果確定
    else NOTIFYING
        E->>S: 保存済み本文の通知だけを再試行
    else 完了済み・UNKNOWN
        E->>E: 業務操作を繰り返さない
    end
    E-->>U: 実行終了
    U-->>H: 結果
    H-->>D: 空のHTTP 202
```

仮応答前にAWS・Bot Token・作品データは取得しません。ping・zako・homeru・入力拒否はSSM・MasterTableを使いません。drawは元返信そのものをComponents V2の作品へ置き換え、結果リンクの別通知はしません。

通常処理は共通時間予算内で最大3回です。安全なRetryableのみ再試行し、NOTIFYINGの操作は再適用しません。残時間不足時は予約時間で安全な失敗通知を試みます。429の待機時間に従い、成否不明はUNKNOWN等で保護します。強制終了・通知失敗の継続には手動調査が必要です。[実行・時間制限](command-execution.md)、[復旧](diagnostics.md#httpコマンドの未完了履歴と手動復旧)

## 定時投稿と残存command

```mermaid
sequenceDiagram
    participant T as EventBridge Scheduler
    participant L as 定時起動Lambda
    participant Q as SQS
    participant W as ワーカーLambda
    participant E as CommandExecutor
    T->>L: 毎正時のscheduled_time
    L->>Q: 該当する投稿先のkind=scheduled
    Q->>W: イベントソースマッピング
    W->>W: worker_inputで形式検証
    W->>E: 共通実行DTO
    E-->>W: 実行結果または例外
    W-->>Q: ReportBatchItemFailures
```

自動投稿はチャンネルへ新規メッセージを送信します。残存kind=commandも同じワーカーで互換受信し、同じ履歴・claimにより受付との二重実行を防ぎます。SQS・DLQ・期限・リース・バッチ部分失敗の契約を維持します。

## 接続確認PING

Interaction type=1は署名と形式を検証した後、AWS・Callback・共通実行処理を使わずHTTP 200で `{"type":1}` を返します。利用者の `/ping` コマンドとは別の経路です。

## mailコマンドのシーケンス

`/mail send` でモーダルを開き、モーダル送信イベントを受け付けて、設定済みのDiscordチャンネルへ問い合わせメッセージを投稿するまでの流れです。`/mail config` による共通窓口の設定は完了している前提です。

図の「受付Lambda」はAPI Gateway経由のHTTP受付・署名検証・`dispatch`・`accept_mail` をまとめています。「Discord」はInteractionの配信、REST API、ユーザーへの表示を表します。送信処理は受付Lambda内で実行し、SQSやワーカーは経由しません。

### モーダルを開く

```mermaid
sequenceDiagram
    autonumber
    actor User as 実行者
    participant Discord as Discord
    participant Intake as 受付Lambda
    participant UseCase as MailCommandUseCase
    participant Repository as MailRepository
    participant Table as DynamoDB ObjectTable

    User->>Discord: /mail send
    Discord->>Intake: APPLICATION_COMMAND（type 2）<br/>POST /interactions
    Intake->>Intake: 署名・Application ID・許可済みサーバーを検証<br/>実行者・実行元・コマンド引数を検証
    Intake->>UseCase: open_modal(実行者ID, サーバーID, チャンネルID)
    UseCase->>Repository: destination()
    Repository->>Table: GetItem（強い整合性）<br/>PK=MAIL_CONFIG / SK=DESTINATION
    Table-->>Repository: 共通送信先の設定
    Repository-->>UseCase: MailDestination または未設定
    UseCase->>UseCase: 設定の存在と許可済みサーバーを確認
    alt 有効な送信先が設定済み
        UseCase->>UseCase: 注入された表示変換でモーダルを生成
        UseCase-->>Intake: 初回応答用モーダル
        Intake-->>Discord: HTTP 200 / Callback type 9<br/>タイトル「AITCへの問い合わせ」
        Discord-->>User: カテゴリ選択・本文入力のモーダルを表示
        Note over User,Intake: custom_idに実行者ID・サーバーID・チャンネルIDを含める<br/>送信者情報が問い合わせ先へ共有される旨を表示
    else 未設定または許可外
        UseCase-->>Intake: InvalidCommand
        Intake-->>Discord: HTTP 200 / Callback type 4 / flags 64
        Discord-->>User: 本人限定で設定エラーを表示
    end
```

モーダルは初回応答として返します。この段階では仮応答・投稿・送信履歴の作成は行いません。カテゴリはLabel（18）内のString Select（3）、本文はLabel（18）内のText Input（4）です。

### モーダル送信からチャンネルへの投稿

以下は入力・送信先・権限が有効で、初回の送信処理が成功する場合です。

```mermaid
sequenceDiagram
    autonumber
    actor User as 実行者
    participant Discord as Discord
    participant Intake as 受付Lambda
    participant UseCase as SendMailUseCase
    participant Repository as MailRepository
    participant Table as DynamoDB ObjectTable
    participant Gateway as DiscordMailGateway
    participant SSM as Parameter Store

    User->>Discord: カテゴリと本文を入力して送信
    Discord->>Intake: MODAL_SUBMIT（type 5）<br/>POST /interactions
    Intake->>Intake: 署名・Application ID・許可済みサーバーを検証
    Intake->>Intake: custom_idと実行者・実行元の一致を検証<br/>部品構造・単一カテゴリ・本文1〜4,000文字を検証
    Intake->>Intake: inquiry_input()でInquiryを生成
    Intake->>Discord: POST /interactions/{id}/{token}/callback<br/>Callback type 5 / flags 64
    Discord-->>Intake: 仮応答を受付
    Discord-->>User: 本人限定の「処理中」表示

    Intake->>UseCase: send(inquiry)
    UseCase->>Repository: destination()
    Repository->>Table: GetItem（強い整合性）<br/>PK=MAIL_CONFIG / SK=DESTINATION
    Table-->>Repository: 最新の共通送信先
    Repository-->>UseCase: MailDestination
    UseCase->>UseCase: 送信先が許可済みサーバーか確認
    Note over UseCase,Table: モーダル表示時の設定を持ち回らず、送信時に取得した設定を使用

    UseCase->>Repository: claim(inquiry, destination)
    Repository->>Table: 条件付きPutItem<br/>PK=MAIL_HISTORY / SK=Interaction ID<br/>attribute_not_exists(PK) / status=PREPARING
    Table-->>Repository: 新規作成に成功
    Repository-->>UseCase: 処理権を取得
    Note over Repository,Table: 送信者ID・送信元/送信先ID・カテゴリ・日時を保存<br/>本文・表示名・Interaction Tokenは保存しない

    UseCase->>Gateway: validate(destination)
    opt この実行のBot通信クライアントが未初期化
        Gateway->>SSM: Bot Tokenを遅延取得<br/>SecureStringを復号して取得
        SSM-->>Gateway: Bot Token
    end
    Gateway->>Discord: GET /channels/{送信先チャンネルID}
    Discord-->>Gateway: 所属サーバー・種別・権限上書き
    Gateway->>Discord: GET /guilds/{送信先サーバーID}
    Discord-->>Gateway: サーバーとロール情報
    Gateway->>Discord: GET /users/@me
    Discord-->>Gateway: BotのユーザーID
    Gateway->>Discord: GET /guilds/{送信先サーバーID}/members/{Bot ID}
    Discord-->>Gateway: Botのロール・タイムアウト情報
    Gateway->>Gateway: 通常テキストチャンネルと所属サーバーを確認<br/>閲覧・送信・埋め込みリンク権限とタイムアウトを検証
    Gateway-->>UseCase: 検証成功

    UseCase->>Repository: finish(Interaction ID, SENDING)
    Repository->>Table: UpdateItem / status=SENDING
    Table-->>Repository: 更新成功
    Repository-->>UseCase: 保存完了
    UseCase->>Gateway: send(inquiry, destination)
    Gateway->>Discord: GET /guilds/{送信元サーバーID}
    Discord-->>Gateway: 送信元サーバー名
    Gateway->>Discord: GET /channels/{送信元チャンネルID}
    Discord-->>Gateway: 送信元チャンネル名
    Gateway->>Gateway: カテゴリ・本文・送信者情報・送信元・日時を<br/>1件の埋め込みメッセージに組み立てる
    Gateway->>Discord: POST /channels/{送信先チャンネルID}/messages<br/>nonce=Interaction ID / enforce_nonce=true<br/>allowed_mentions.parse=[]
    Discord->>Discord: 設定済みチャンネルに問い合わせを投稿
    Discord-->>Gateway: 投稿ID
    Gateway-->>UseCase: 投稿ID
    UseCase->>Repository: finish(Interaction ID, SUCCESS, 投稿ID)
    Repository->>Table: UpdateItem / status=SUCCESS / message_id=投稿ID
    Table-->>Repository: 更新成功
    Repository-->>UseCase: 保存完了
    UseCase-->>Intake: 送信完了メッセージ
    Intake->>Discord: PATCH /webhooks/{application_id}/{token}/messages/@original<br/>メンション通知なしで元の仮応答を編集
    Discord-->>Intake: 更新成功
    Discord-->>User: 本人限定で送信完了を表示
    Intake-->>Discord: 元のHTTPリクエストに空のHTTP 202を返す
```

`Callback type 5` は仮応答の種類で、受信イベントの `MODAL_SUBMIT（type 5）` とは別の値です。仮応答と最終結果は本人限定ですが、問い合わせメッセージは共通窓口チャンネルの閲覧権限を持つメンバーに公開されます。

### 重複受信・失敗時の分岐

| 発生箇所 | 処理 |
| --- | --- |
| 署名・実行元の検証失敗 | HTTP 400 / 401 / 403などで拒否し、投稿しません。 |
| モーダルの実行者・実行元の不一致や入力不正 | 本人限定の即時エラーを返し、仮応答・履歴作成・投稿を行いません。 |
| 初回Callbackが既に受付済み | 以降の設定取得・履歴作成・投稿を実行せず、HTTP 202を返します。 |
| 最新の送信先が未設定・許可外 | 仮応答を本人限定の設定エラーに置き換え、投稿しません。 |
| 条件付きPutItemで同じInteraction IDの履歴が存在 | `status()` で保存済み状態を読み、対応する結果を本人へ通知します。再投稿しません。 |
| 権限不足など投稿前の失敗、またはDiscordによる明確な拒否 | `FAILED` を保存し、本人へ送信失敗を通知します。 |
| 通信断などで送信結果を判定できない | `UNKNOWN` を保存し、本人へ結果不明を通知します。自動再送しません。 |
| Lambda停止などで `PREPARING` / `SENDING` のまま残った履歴 | 同じイベントで処理権を取り直さず、結果不明として扱います。 |
| 投稿後の履歴更新に失敗 | 投稿済みの可能性を本人へ案内します。既存の履歴により再投稿を防ぎます。 |
| 最終結果のPATCHに失敗 | 固定文のエラーログを残します。問い合わせを再投稿しません。 |

詳細は [mailの仕様・設定・障害時の扱い](mail.md) を参照してください。

## 参照先

- [受付ユースケース](../lambda/application/usecases/command_execution_usecase.py)
- [共通実行管理](../lambda/application/services/command_executor.py)
- [共通入力変換](../lambda/adapters/inbound/discord/command_input.py)
- [SQSメッセージ仕様](message.md)
