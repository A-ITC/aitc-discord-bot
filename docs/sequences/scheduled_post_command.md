# scheduled_postコマンドのシーケンス

手動実行と定時実行は、どちらも `ScheduledPostStrategy` で月替わり・周年のお知らせを投稿します。年を含む文面では、手動実行はInteractionの時刻、定時実行はイベントの予定時刻をJSTに変換して年を求めます。

## 手動実行

AITCサーバーの指定管理者が `/scheduled_post` を実行する場合の流れです。`type` は `JAN`〜`DEC` または `ANNUAL` です。お知らせは実行元チャンネルに新規投稿し、投稿へのリンクは実行者にだけ返します。

```mermaid
sequenceDiagram
    actor User as 管理者
    participant D as Discord
    participant H as command_intake_handler
    participant U as DiscordSlashCommandUseCase
    participant E as CommandExecutor
    participant S as ScheduledPostStrategy
    participant R as コマンド履歴・お知らせ履歴
    participant P as DiscordAnnouncementPublisher
    participant N as ResultNotifier
    User->>D: /scheduled_post type:ANNUAL
    D->>H: APPLICATION_COMMAND（Type 2）
    H->>H: 署名・実行元を検証し、入力を正規化
    H->>U: execute（実行元チャンネル・type・ロール）
    U->>D: Callback type 5（本人限定）
    U->>R: Interaction IDで受付を記録
    U->>E: execute（CommandExecutionInput）
    E->>S: CommandPlanner経由でtype・AITCサーバー・管理者ロールを検証
    E->>R: 履歴確認・実行権取得・期限確認
    alt 検証に成功し、投稿可能
        E->>S: execute
        S->>P: channel_guild
        P->>D: 投稿先チャンネルの所属サーバーを取得
        D-->>P: チャンネル情報
        P-->>S: 所属サーバーID
        S->>S: AITCサーバー所属を確認し、本文を生成
        S->>R: SENDING
        S->>P: publish
        P->>D: 実行元チャンネルへ新規メッセージをPOST
        D-->>P: 投稿結果
        P-->>S: 投稿ID
        S->>R: DELIVERED（投稿IDを保存）
        S-->>E: 投稿処理完了
        E->>R: NOTIFYING（投稿リンクを保存）
    else 引数・権限・投稿先が拒否された場合
        E->>R: NOTIFYING（拒否理由を保存）
    end
    E->>N: 保存済みの結果を通知
    N->>D: 本人限定の元返信をPATCH（投稿リンクまたは拒否理由）
    N->>R: SUCCESSまたはFAILED
    E-->>U: 実行終了
    U-->>H: DiscordSlashCommandUseCaseOutput
    H-->>D: 空のHTTP 202
```

同じInteractionの重複受信は履歴で判定します。投稿済みの場合は保存済みの投稿IDを使い、通知待ちの場合は保存済みの結果通知から再開します。受付失敗や共通の再試行は [DiscordSlashCommandUseCase](usecases.md#discordslashcommandusecase) を参照してください。

## 定時実行

EventBridge Schedulerは、月替わりを毎月1日の午前0時、周年を毎年5月9日の午前0時に起動します。どちらもJSTです。投稿先は `AnnouncementChannelId` で指定します。

```mermaid
sequenceDiagram
    participant T as EventBridge Scheduler
    participant H as command_scheduler_handler
    participant U as CommandSchedulerUseCase
    participant Q as SQS
    participant W as command_worker_handler
    participant E as CommandExecutor
    participant S as ScheduledPostStrategy
    participant R as お知らせ履歴
    participant P as DiscordAnnouncementPublisher
    participant D as Discord
    T->>H: scheduled_timeとannouncement（monthlyまたはanniversary）
    H->>H: 予定時刻と投稿区分を解析
    alt 投稿先が未設定
        H-->>T: queued=0（disabled）
    else 投稿先が設定済み
        H->>U: enqueue_announcement（予定時刻・投稿区分・投稿先）
        U->>U: 許可ギルドとJSTの予定日時を検証
        U->>U: 月に対応するJAN〜DEC、またはANNUALを決定
        alt 予定時刻より前、または予定時刻から5分超過
            U-->>H: queued=0（outside_window）
        else 投入可能
            U->>Q: kind=announcement（投稿先・scheduled_at・type）
            U-->>H: queued=1
        end
        H-->>T: 投入件数と結果
    end
    opt ジョブを投入した場合
        Q-->>W: SQSイベント
        W->>W: 本文を検証し、実行IDと期限を生成
        W->>E: execute（CommandExecutionInput）
        E->>S: CommandPlanner経由でtypeを検証
        E->>R: 履歴確認・実行権取得
        alt 実行期限切れ
            E->>R: EXPIRED
        else 新規実行または再試行が可能
            E->>S: execute
            S->>P: channel_guild
            P->>D: 投稿先チャンネルの所属サーバーを取得
            D-->>P: チャンネル情報
            P-->>S: 所属サーバーID
            S->>S: AITCサーバー所属と実行期限を再確認
            alt 照会中に期限切れ
                S->>R: EXPIRED
            else 投稿可能
                S->>S: 予定時刻をもとに本文を生成
                S->>R: SENDING
                S->>P: publish
                P->>D: 設定済みチャンネルへ新規メッセージをPOST
                D-->>P: 投稿結果
                P-->>S: 投稿ID
                S->>R: DELIVERED（投稿IDを保存）
                S-->>E: 投稿処理完了
                E->>R: SUCCESS
            end
        end
        E-->>W: 実行終了
        W-->>Q: 処理済みレコードをbatchItemFailuresに含めず返却
    end
```

定時ジョブの重複判定にはギルドID・投稿種別・予定時刻を使います。配信済みのジョブを再受信した場合は履歴の確定から再開します。再試行が必要なレコードはワーカーが `batchItemFailures` に含めて返し、次回の実行でも予定時刻から5分の期限を確認します。送信の成否が不明な場合は `UNKNOWN` を記録して再送を止めます。手動実行で送信の成否が不明な場合は、元返信でチャンネルの確認を案内します。

[月替わり・周年投稿の設定と履歴](../commands/scheduled_post.md) / [Usecaseのシーケンス](usecases.md) / [シーケンス一覧](README.md)
