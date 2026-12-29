# zakoコマンドのシーケンス

`/zako` は `ZakoStrategy` でカテゴリと本文を抽選し、`ResultNotifier` が保存済み本文に対応する画像を添えて公開返信します。

```mermaid
sequenceDiagram
    actor User as 実行者
    participant D as Discord
    participant H as command_intake_handler
    participant U as DiscordSlashCommandUseCase
    participant E as CommandExecutor
    participant S as ZakoStrategy
    participant R as コマンド履歴・Execution
    participant N as ResultNotifier
    participant P as zako_result
    User->>D: /zako
    D->>H: APPLICATION_COMMAND（Type 2）
    H->>H: 署名・実行元・入力形式を検証してDTOへ変換
    H->>U: execute(DiscordSlashCommandUseCaseInput)
    U->>D: Callback type 5（公開）
    U->>R: receive
    U->>E: execute(CommandExecutionInput)
    E->>S: CommandPlanner経由でvalidate（引数なし）
    E->>R: 履歴確認・claim
    E->>S: execute
    S->>S: zako_rules.drawでカテゴリ・本文を抽選
    S-->>E: 返答本文
    E->>R: begin_notification（本文、NOTIFYING）
    E->>N: send
    N->>R: 保存済み本文を取得
    N->>P: prepare_zako_reply(本文)
    alt Type Aの本文
        P->>P: image/zako/typeAから画像を抽選
    else Type Bの本文
        P->>P: image/zako/typeB/thumbnail.pngを使用
    end
    P-->>N: Components V2と画像の添付データ
    N->>D: 元の公開返信をPATCH（本文・サムネイル）
    N->>R: complete_notification（SUCCESS）
    E-->>U: 実行終了
    U-->>H: DiscordSlashCommandUseCaseOutput
    H-->>D: 空のHTTP 202
    D-->>User: 本文と画像を表示
```

本文は履歴に保存しますが、画像は履歴へ保存しません。通知だけを再試行する場合は本文を再抽選せず、Type Aの画像は送信ごとに選び直します。引数や管理者ロールは不要で、SSM・MasterTableを利用しません。

[Usecaseのシーケンス](usecases.md#discordslashcommandusecase) / [zakoの仕様](../zako.md) / [シーケンス一覧](README.md)
