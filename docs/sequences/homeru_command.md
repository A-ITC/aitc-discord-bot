# homeruコマンドのシーケンス

`/homeru` は `HomeruStrategy` でほめ言葉を1つ選び、本文だけの公開返信を行います。

```mermaid
sequenceDiagram
    actor User as 実行者
    participant D as Discord
    participant H as command_intake_handler
    participant U as DiscordSlashCommandUseCase
    participant E as CommandExecutor
    participant S as HomeruStrategy
    participant R as コマンド履歴・Execution
    participant N as ResultNotifier
    User->>D: /homeru
    D->>H: APPLICATION_COMMAND（Type 2）
    H->>H: 署名・実行元・入力形式を検証してDTOへ変換
    H->>U: execute(DiscordSlashCommandUseCaseInput)
    U->>D: Callback type 5（公開）
    U->>R: receive
    U->>E: execute(CommandExecutionInput)
    E->>S: CommandPlanner経由でvalidate（引数なし）
    E->>R: 履歴確認・claim
    E->>S: execute
    S->>S: homeru_rules.drawでほめ言葉を等確率で選択
    S-->>E: 返答本文
    E->>R: begin_notification（本文、NOTIFYING）
    E->>N: send
    N->>R: 保存済み本文を取得
    N->>D: 元の公開返信をPATCH（本文・メンションなし）
    N->>R: complete_notification（SUCCESS）
    E-->>U: 実行終了
    U-->>H: DiscordSlashCommandUseCaseOutput
    H-->>D: 空のHTTP 202
    D-->>User: ほめ言葉を表示
```

引数・管理者ロール・画像は不要です。SSM・MasterTableを利用しません。通知だけを再試行する場合は保存済み本文を送り、ほめ言葉を再抽選しません。

[Usecaseのシーケンス](usecases.md#discordslashcommandusecase) / [homeruの仕様](../homeru.md) / [シーケンス一覧](README.md)
