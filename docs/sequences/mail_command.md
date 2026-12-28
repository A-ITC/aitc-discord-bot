# mailコマンドのシーケンス

`/mail config` による共通窓口の設定、`/mail send` によるモーダル表示、モーダル送信からDiscordチャンネルへの問い合わせ投稿を記載します。モーダル表示と送信の図は共通窓口が設定済みの前提です。

図の「受付Lambda」はAPI Gateway経由のHTTP受付・署名検証・`dispatch`・入力変換をまとめています。Type 2は `DiscordSlashCommandUseCase`、Type 5は `DiscordModalUseCase` へDTOを渡します。「Discord」はInteractionの配信、REST API、ユーザーへの表示を表します。送信処理は受付Lambda内で実行し、SQSやワーカーは経由しません。

## 問い合わせ先の設定：mail config

AITCの指定管理者がBot共通の送信先を設定します。Slash Commandですが、仮応答と結果は本人限定です。

```mermaid
sequenceDiagram
    actor User as 実行者
    participant Discord as Discord
    participant Intake as command_intake_handler
    participant Command as DiscordSlashCommandUseCase
    participant Service as MailCommandService
    participant Auth as ManagementAuthorization
    participant Gateway as DiscordMailGateway
    participant Repository as MailRepository
    participant SSM as Parameter Store
    User->>Discord: /mail config guild:... channel:...
    Discord->>Intake: APPLICATION_COMMAND（Type 2）
    Intake->>Intake: 署名・実行元・入力形式を検証しDTO生成
    Intake->>Command: execute(DiscordSlashCommandUseCaseInput)
    Command->>Discord: Callback type 5 / flags=64
    Discord-->>Command: 初回応答の受付結果
    alt 新しく受付済み
        alt 設定引数が有効
            Command->>Service: 遅延取得してconfigure
            Service->>Auth: require_management（実行元・ロール一覧・管理対象サーバー）
            alt AITCサーバーの指定管理者
                Auth-->>Service: 権限確認成功
                Service->>Service: 送信先が許可済みサーバーか確認
                Service->>Gateway: validate(destination)
                opt Bot通信が未初期化
                    Gateway->>SSM: Bot Tokenを遅延取得
                    SSM-->>Gateway: Bot Token
                end
                Gateway->>Discord: チャンネル・所属・Botの権限を照会
                Gateway-->>Service: 検証成功
                Service->>Repository: configure(destination, revision=Interaction ID)
                Repository-->>Service: 保存結果（古いrevisionは拒否）
                Service-->>Command: 設定結果またはエラー
            else 管理権限なし
                Auth-->>Service: InvalidCommand
                Service-->>Command: 権限エラー
            end
        else 設定引数の不備
            Command->>Command: 入力変換時のエラーを案内文にする
        end
        Command->>Discord: 元返信をPATCH（本人限定・メンションなし）
        Discord-->>User: 設定結果を表示
    else 初回応答済み
        Note over Command,Repository: 設定を変更しない
    end
    Command-->>Intake: DiscordSlashCommandUseCaseOutput
    Intake-->>Discord: 空のHTTP 202
```

引数の不足・不正なID・ロール情報の形式不備は、アダプターで入力へ保持し、仮応答後に案内します。その場合は設定Serviceを取得しません。送信先の設定は共通窓口に保存し、問い合わせ本文や送信履歴は作成しません。

## モーダルを開く：mail send

```mermaid
sequenceDiagram
    autonumber
    actor User as 実行者
    participant Discord as Discord
    participant Intake as 受付Lambda
    participant Command as DiscordSlashCommandUseCase
    participant Service as MailCommandService
    participant Repository as MailRepository
    participant Table as DynamoDB ObjectTable

    User->>Discord: /mail send
    Discord->>Intake: APPLICATION_COMMAND（type 2）<br/>POST /interactions
    Intake->>Intake: 署名・Application ID・許可済みサーバーを検証<br/>実行者・実行元・コマンド引数を検証
    Intake->>Command: execute(DiscordSlashCommandUseCaseInput)
    Command->>Service: open_modal(実行者ID, サーバーID, チャンネルID)
    Service->>Repository: destination()
    Repository->>Table: GetItem（強い整合性）<br/>PK=MAIL_CONFIG / SK=DESTINATION
    Table-->>Repository: 共通送信先の設定
    Repository-->>Service: MailDestination または未設定
    Service->>Service: 設定の存在と許可済みサーバーを確認
    alt 有効な送信先が設定済み
        Service->>Service: 注入された表示変換でモーダルを生成
        Service-->>Command: 初回応答用モーダル
        Command-->>Intake: DiscordSlashCommandUseCaseOutput
        Intake-->>Discord: HTTP 200 / Callback type 9<br/>タイトル「AITCへの問い合わせ」
        Discord-->>User: カテゴリ選択・本文入力のモーダルを表示
        Note over User,Intake: custom_idに実行者ID・サーバーID・チャンネルIDを含める<br/>送信者情報が問い合わせ先へ共有される旨を表示
    else 未設定または許可外
        Service-->>Command: InvalidCommand
        Command-->>Intake: 本人限定の案内を含むOutput
        Intake-->>Discord: HTTP 200 / Callback type 4 / flags 64
        Discord-->>User: 本人限定で設定エラーを表示
    end
```

モーダルは初回応答として返します。この段階では仮応答・投稿・送信履歴の作成は行いません。カテゴリはLabel（18）内のString Select（3）、本文はLabel（18）内のText Input（4）です。

## モーダル送信からチャンネルへの投稿

以下は入力・送信先・権限が有効で、初回の送信処理が成功する場合です。

```mermaid
sequenceDiagram
    autonumber
    actor User as 実行者
    participant Discord as Discord
    participant Intake as 受付Lambda
    participant Modal as DiscordModalUseCase
    participant Service as SendMailService
    participant Repository as MailRepository
    participant Table as DynamoDB ObjectTable
    participant Gateway as DiscordMailGateway
    participant SSM as Parameter Store

    User->>Discord: カテゴリと本文を入力して送信
    Discord->>Intake: MODAL_SUBMIT（type 5）<br/>POST /interactions
    Intake->>Intake: 署名・Application ID・許可済みサーバーを検証
    Intake->>Intake: custom_idと実行者・実行元の一致を検証<br/>部品構造・単一カテゴリ・本文1〜4,000文字を検証
    Intake->>Intake: inquiry_input()でInquiryを生成
    Intake->>Modal: execute(DiscordModalUseCaseInput)
    Modal->>Discord: POST /interactions/{id}/{token}/callback<br/>Callback type 5 / flags 64
    Discord-->>Modal: 仮応答を受付
    Discord-->>User: 本人限定の「処理中」表示

    Modal->>Service: send(inquiry)
    Service->>Repository: destination()
    Repository->>Table: GetItem（強い整合性）<br/>PK=MAIL_CONFIG / SK=DESTINATION
    Table-->>Repository: 最新の共通送信先
    Repository-->>Service: MailDestination
    Service->>Service: 送信先が許可済みサーバーか確認
    Note over Service,Table: モーダル表示時の設定を持ち回らず、送信時に取得した設定を使用

    Service->>Repository: claim(inquiry, destination)
    Repository->>Table: 条件付きPutItem<br/>PK=MAIL_HISTORY / SK=Interaction ID<br/>attribute_not_exists(PK) / status=PREPARING
    Table-->>Repository: 新規作成に成功
    Repository-->>Service: 処理権を取得
    Note over Repository,Table: 送信者ID・送信元/送信先ID・カテゴリ・日時を保存<br/>本文・表示名・Interaction Tokenは保存しない

    Service->>Gateway: validate(destination)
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
    Gateway-->>Service: 検証成功

    Service->>Repository: finish(Interaction ID, SENDING)
    Repository->>Table: UpdateItem / status=SENDING
    Table-->>Repository: 更新成功
    Repository-->>Service: 保存完了
    Service->>Gateway: send(inquiry, destination)
    Gateway->>Discord: GET /guilds/{送信元サーバーID}
    Discord-->>Gateway: 送信元サーバー名
    Gateway->>Discord: GET /channels/{送信元チャンネルID}
    Discord-->>Gateway: 送信元チャンネル名
    Gateway->>Gateway: カテゴリ・本文・送信者情報・送信元・日時を<br/>1件の埋め込みメッセージに組み立てる
    Gateway->>Discord: POST /channels/{送信先チャンネルID}/messages<br/>nonce=Interaction ID / enforce_nonce=true<br/>allowed_mentions.parse=[]
    Discord->>Discord: 設定済みチャンネルに問い合わせを投稿
    Discord-->>Gateway: 投稿ID
    Gateway-->>Service: 投稿ID
    Service->>Repository: finish(Interaction ID, SUCCESS, 投稿ID)
    Repository->>Table: UpdateItem / status=SUCCESS / message_id=投稿ID
    Table-->>Repository: 更新成功
    Repository-->>Service: 保存完了
    Service-->>Modal: 送信完了メッセージ
    Modal->>Discord: PATCH /webhooks/{application_id}/{token}/messages/@original<br/>メンション通知なしで元の仮応答を編集
    Discord-->>Modal: 更新成功
    Discord-->>User: 本人限定で送信完了を表示
    Modal-->>Intake: DiscordModalUseCaseOutput
    Intake-->>Discord: 元のHTTPリクエストに空のHTTP 202を返す
```

`Callback type 5` は仮応答の種類で、受信イベントの `MODAL_SUBMIT（type 5）` とは別の値です。仮応答と最終結果は本人限定ですが、問い合わせメッセージは共通窓口チャンネルの閲覧権限を持つメンバーに公開されます。

## 重複受信・失敗時の分岐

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

詳細は [mailの仕様・設定・障害時の扱い](../mail.md) を参照してください。

[Usecaseごとの全体フロー](usecases.md) / [シーケンス一覧](README.md)

## 参照先

- [受付ユースケース](../../lambda/application/usecases/discord_slash_command_usecase.py)
- [モーダルユースケース](../../lambda/application/usecases/discord_modal_usecase.py)
- [窓口確認・設定](../../lambda/application/services/mail_command_service.py)
- [管理権限の確認](../../lambda/domain/services/management_authorization.py)
- [問い合わせ送信](../../lambda/application/services/send_mail_service.py)
- [mailの入力変換](../../lambda/adapters/inbound/discord/mail.py)
