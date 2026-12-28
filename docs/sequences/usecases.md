# Usecaseのシーケンス

HTTPの入口は `command_intake_handler.py` です。署名検証後にJSONとInteraction Typeを解析し、PING以外ではApplication ID・許可サーバー・実行コンテキストを検証します。アダプターが入力を専用DTOへ変換し、各Usecaseへ渡します。検証に失敗した場合はUsecaseを実行せずHTTP 400・401・403などを返します。Type 3・4は未対応です。

図中のDiscordへのCallback・最終返信は `InteractionResponder` の実装経由で行います。Interaction TypeとCallbackのtypeは別の番号体系です。例えば受信Type 5はモーダル送信、Callback type 5は仮応答を表します。

## DiscordPingUseCase

接続確認のPING（Type 1）を受け、同期的にPONGを返します。利用者の `/ping` は [pingコマンド](ping_command.md) の経路です。

```mermaid
sequenceDiagram
    participant D as Discord
    participant H as command_intake_handler
    participant U as DiscordPingUseCase
    D->>H: POST /interactions（PING、Type 1）
    H->>H: 署名・JSON・Typeを検証
    H->>U: execute(DiscordPingUseCaseInput)
    U-->>H: DiscordPingUseCaseOutput（type=1）
    H-->>D: HTTP 200 / PONG
```

ギルド・コマンド情報・Interaction Tokenを要求せず、AWS・Callback API・コマンド履歴を利用しません。

## DiscordSlashCommandUseCase

APPLICATION_COMMAND（Type 2）のSlash Commandと、ユーザー・メッセージのコンテキストメニューを受け付けます。通常コマンド、`/mail send`、`/mail config` で応答方法を分けます。

```mermaid
sequenceDiagram
    actor User as 実行者
    participant D as Discord
    participant H as command_intake_handler
    participant U as DiscordSlashCommandUseCase
    participant R as コマンド履歴
    participant E as CommandExecutor
    participant M as MailCommandService
    participant S as 選択されたGatchaStrategy
    participant A as ManagementAuthorization
    User->>D: コマンド実行
    D->>H: POST /interactions（APPLICATION_COMMAND、Type 2）
    H->>H: 署名・実行元・入力形式を検証しDTOへ変換
    H->>U: execute(DiscordSlashCommandUseCaseInput)
    alt mail send
        U->>M: 遅延取得してopen_modal
        M-->>U: モーダル、または設定エラー
        U-->>H: responseまたはmessageを含むOutput
        H-->>D: HTTP 200 / モーダルtype 9、または本人限定type 4
        D-->>User: モーダルまたは案内を表示
    else mail config
        U->>D: Callback type 5 / flags=64
        D-->>U: 初回応答の受付結果
        alt 新しく受付済み
            alt 設定引数が有効
                U->>M: 遅延取得してconfigure
                M->>A: require_management
                A-->>M: 権限確認成功またはInvalidCommand
                M-->>U: 設定結果またはエラー
            else 設定引数の不備
                U->>U: 入力変換時のエラーを案内文にする
            end
            U->>D: 元返信をPATCH（本人限定）
        else 初回応答済み
            Note over U,M: 設定処理を実行しない
        end
        U-->>H: DiscordSlashCommandUseCaseOutput
        H-->>D: 空のHTTP 202
    else 通常コマンド・コンテキストメニュー
        U->>D: Callback type 5（Slashは公開、メニューはflags=64）
        D-->>U: 初回応答の受付結果
        U->>R: 遅延取得してreceive（重複履歴は維持）
        loop 共通時間予算内で最大3回、安全なRetryableのみ再試行
            U->>E: execute(CommandExecutionInput)
            opt gatchaの管理コマンド
                E->>S: CommandPlanner経由でvalidate
                S->>A: require_management
                A-->>S: 権限確認成功またはInvalidCommand
            end
            E->>E: 実行計画と履歴を確認し、実行権を取得
            E->>E: 業務操作を実行、または拒否理由を保存
            E->>D: 操作結果の返信、または保存済み結果の通知
            E-->>U: 完了または例外
        end
        U-->>H: DiscordSlashCommandUseCaseOutput
        H-->>D: 空のHTTP 202
    end
```

通常コマンドは仮応答前にAWS・Bot Token・作品データを取得しません。受付履歴の保存に失敗した場合は業務操作を行わず、安全に通知できるときだけ元返信を受付失敗の案内へ置き換えます。予算切れでは予約時間で終了処理を試み、429の待機時間を守れない場合や成否不明の障害では未完了のまま手動調査へ回します。完了した業務操作は再適用せず、NOTIFYINGなら保存済み結果の通知だけを再開します。

`/mail send` は同期応答でモーダルを開くため、窓口設定だけを仮応答なしで確認します。`/mail config` は入力変換時に判明した設定引数の不備も、本人限定の仮応答後に通知します。各コマンドの詳細は [シーケンス一覧](README.md) を参照してください。

## DiscordModalUseCase

現在はmailのモーダル送信（Type 5）を扱います。アダプターが `custom_id` と実行者・実行元の一致、部品構造・カテゴリ・本文を検証して `Inquiry` を生成します。

```mermaid
sequenceDiagram
    actor User as 実行者
    participant D as Discord
    participant H as command_intake_handler
    participant U as DiscordModalUseCase
    participant S as SendMailService
    User->>D: モーダルを送信
    D->>H: POST /interactions（MODAL_SUBMIT、Type 5）
    H->>H: 署名・実行元・モーダル入力を検証
    H->>U: execute(DiscordModalUseCaseInput)
    U->>D: Callback type 5 / flags=64
    D-->>U: 初回応答の受付結果
    alt 新しく受付済み
        U->>S: 遅延取得してsend(inquiry)
        S->>S: 最新窓口確認・重複防止・投稿・送信状態保存
        S-->>U: 送信結果または例外
        U->>D: 元返信をPATCH（本人限定・メンションなし）
        D-->>User: 送信結果の表示
    else 初回応答済み
        Note over U,S: サービス取得・送信・最終返信を行わない
    end
    U-->>H: DiscordModalUseCaseOutput
    H-->>D: 空のHTTP 202
```

入力不正はUsecaseへ渡さず本人限定の即時エラーを返します。送信結果が不明な場合や最終返信に失敗した場合も、問い合わせを自動再送しません。送信・履歴の詳細は [mailコマンド](mail_command.md) を参照してください。

## CommandSchedulerUseCase

このUsecaseの入口はDiscordのコマンドではなくEventBridge Schedulerです。`command_scheduler_handler.py` が予定時刻を解析してDTOへ変換し、Usecaseが定時コマンドをSQSへ投入します。Discordへの投稿は別のワーカー呼び出しで行います。

```mermaid
sequenceDiagram
    participant T as EventBridge Scheduler
    participant H as command_scheduler_handler
    participant U as CommandSchedulerUseCase
    participant G as gatcha_rules
    participant R as TimerRepository
    participant Q as SQS
    participant W as command_worker_handler
    participant E as CommandExecutor
    participant L as DeliveryService
    participant WS as WorkSelectionService
    participant D as Discord
    T->>H: 毎正時のscheduled_time
    H->>H: 設定を確認し、scheduled_timestampで日時へ変換
    H->>U: execute(CommandSchedulerUseCaseInput)
    U->>G: scheduled_slot（予定日時）
    alt タイムゾーンなし、または正時以外
        G-->>U: InvalidCommand
        U-->>H: InvalidCommand
        H-->>T: 例外を再送出
    else 正時
        G-->>U: JSTの投稿枠（ScheduleSlot）
        U->>U: 予定時刻から5分以内か確認
        alt 実行窓内
            U->>R: list_active()（ここでAWS依存を初期化）
            R-->>U: 有効なタイマー
            U->>U: JSTの投稿枠と許可ギルドを照合
            loop 対象の投稿先ごと
                U->>Q: 決定的なIDのkind=scheduledを投入
            end
            U-->>H: CommandSchedulerUseCaseOutput（queued）
        else 実行窓外
            U-->>H: Output（queued=0、outside_window）
        end
        H-->>T: 投入件数と実行結果
    end
    Note over Q,W: 投入されたジョブは別のLambda呼び出しで実行
    Q-->>W: SQSイベント
    W->>W: 本文検証・worker_input変換
    W->>E: execute(CommandExecutionInput)
    E->>E: 履歴を確認し、実行権を取得
    E->>L: deliver
    L->>R: タイマーを確認
    L->>L: AUTOの配信ロックを取得
    L->>WS: load_selection（AUTO）
    WS-->>L: 配信ごとのWorkSelection
    loop 配信候補の選択と準備
        L->>WS: select_work
        WS-->>L: 選んだ作品
        L->>L: WorkPreparerで準備し、登録状態を確認
        alt 準備できない場合または登録解除済み
            L->>WS: exclude_workして引き直す
        else 配信可能
            L->>R: 送信前にタイマーを再確認
            L->>D: 投稿先チャンネルへ新規投稿
        end
    end
    L->>L: 配信ロックを解放
    L-->>E: 配信処理終了
    E-->>W: 完了または例外
    W-->>Q: 再試行が必要なIDだけbatchItemFailuresで返却
```

投入件数は投稿成功件数ではありません。SQS投入に失敗した場合は例外を再送出します。ワーカーはタイマー変更・期限切れ・完了済み履歴を確認し、成否不明の公開投稿は再送しません。残存する `kind=command` も同じワーカーで受け付け、HTTP側と同じ履歴・実行権を使います。抽選と配信の詳細は [gatchaコマンド](gatcha_command.md) を参照してください。

[シーケンス一覧](README.md) / [コード構成](../code-structure.md) / [コマンド実行仕様](../command-execution.md)
