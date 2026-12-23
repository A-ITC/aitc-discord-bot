# pingコマンドのシーケンス

`/ping` はAPPLICATION_COMMANDとして `DiscordSlashCommandUseCase` へ渡し、`PingStrategy` が `Pong!` を生成します。接続確認PING（Type 1）の [DiscordPingUseCase](usecases.md#discordpingusecase) とは別の経路です。

```mermaid
sequenceDiagram
    actor User as 実行者
    participant D as Discord
    participant H as command_intake_handler
    participant U as DiscordSlashCommandUseCase
    participant E as CommandExecutor
    participant S as PingStrategy
    participant R as コマンド履歴・Execution
    participant N as ResultNotifier
    User->>D: /ping
    D->>H: APPLICATION_COMMAND（Type 2）
    H->>H: 署名・実行元・入力形式を検証してDTOへ変換
    H->>U: execute(DiscordSlashCommandUseCaseInput)
    U->>D: Callback type 5（公開）
    U->>R: receive
    U->>E: execute(CommandExecutionInput)
    E->>S: CommandPlanner経由でvalidate（引数なし）
    E->>R: 履歴確認・claim
    E->>S: execute
    S-->>E: Pong!
    E->>R: begin_notification（Pong!、NOTIFYING）
    E->>N: send
    N->>R: 保存済み本文を取得
    N->>D: 元の公開返信をPATCH（Pong!、メンションなし）
    N->>R: complete_notification（SUCCESS）
    E-->>U: 実行終了
    U-->>H: DiscordSlashCommandUseCaseOutput
    H-->>D: 空のHTTP 202
    D-->>User: Pong!を表示
```

SSM・Bot Token・MasterTable・gatchaの設定を取得しません。履歴保存・実行権・通知だけの再試行は共通処理を使います。受付失敗や重複の扱いは [Usecaseのシーケンス](usecases.md#discordslashcommandusecase) を参照してください。

[シーケンス一覧](README.md) / [実装](../../lambda/domain/strategies/ping_strategy.py)
