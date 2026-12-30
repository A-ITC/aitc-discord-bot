# `/omikuji` のシーケンス

`/omikuji` を実行するか、結果カードの「おみくじを引く」を押すと、その操作をした人のおみくじを抽選し、チャンネルに新しい結果カードを公開します。ボタンはチャンネルの誰でも使えます。実行回数や待ち時間の制限は設けません。

## 受付から公開返信まで

```mermaid
sequenceDiagram
    actor User as 実行者
    participant D as Discord
    participant H as command_intake_handler
    participant U as DiscordSlashCommandUseCase
    participant E as CommandExecutor
    participant R as コマンド履歴・Execution
    participant S as OmikujiStrategy
    participant N as ResultNotifier
    participant P as omikuji_result

    alt スラッシュコマンド
        User->>D: /omikuji（引数なし）
        D->>H: APPLICATION_COMMAND（Type 2）
    else 結果カードから引き直し
        User->>D: 「おみくじを引く」を押す
        D->>H: MESSAGE_COMPONENT（Type 3）
    end
    H->>H: Discordの署名を検証
    opt ボタンからの実行
        H->>H: ボタンの種別とcustom_id（omikuji:redraw）を検証
    end
    H->>H: Application ID・許可サーバー・実行者情報を検証
    opt ボタンからの実行
        H->>H: 押下した人の情報と押下時のID・トークンで引数なしのomikuji入力に変換
    end
    H->>U: 公開返信のコマンド入力を渡す
    U->>D: 今回のInteractionにCallback type 5（公開の仮応答）
    U->>R: 今回のInteraction IDで受付を記録（QUEUED）
    U->>E: コマンドを実行
    E->>S: CommandPlanner経由で引数なしを検証
    E->>R: 履歴を確認し、実行権を取得（RUNNING）
    E->>S: おみくじを引く
    S->>S: 運勢6種類とラッキーアイテム18種類からそれぞれ等確率で抽選
    loop 縁故・学業・創作・健康の各項目
        S->>S: 良・可・悪を等確率で抽選し、対応する候補文を1つ選ぶ
    end
    S-->>E: 運勢・アイテム名・4項目の評価と文言・実行者・日時
    E->>R: 抽選結果をnotification_textに保存（NOTIFYING）
    E->>N: 結果を通知
    N->>R: 保存済みの抽選結果を取得
    N->>P: 結果カードを作成
    P->>P: 運勢に対応する色・絵文字・添付画像を選択
    P-->>N: Components V2と画像の添付データ
    N->>D: 今回のInteractionの公開仮応答をPATCH
    D-->>User: 新しい結果カードを表示
    N->>R: 通知完了を記録（SUCCESS）
    E-->>U: 実行終了
    U-->>H: 処理結果
    H-->>D: 空のHTTP 202
```

## 結果カードと再試行

- `Container` に運勢ごとのアクセント色を設定します。上部の `Section` に見出し、実行者のユーザー名と通知なしのメンション、運勢、ラッキーアイテム名を表示し、該当する運勢の画像をサムネイルとして添付します。区切り線の下に4項目の評価と文言を並べ、ボタンのすぐ上に実行日をDiscordの短い日付形式（`<t:UNIX秒:d>`）で表示します。日付は閲覧者の言語とタイムゾーンに従います。
- `notification_text` には運勢を識別する値、アイテム名、4項目の評価と文言、実行者と操作時刻をJSON文字列で保存します。画像は、ビルドに同梱した6枚から保存済みの運勢を使って特定します。
- 同じInteractionが再送された場合は、既存の履歴と実行権で二重実行を防ぎます。`NOTIFYING` から再開する場合は、保存済みの結果と同じ画像で、その操作の公開返信へのPATCHだけを再試行します。別のクリックには別のInteraction IDが発行されるため、新しく抽選します。

[issue #6](https://github.com/A-ITC/aitc-discord-bot/issues/6) / [Usecaseのシーケンス](usecases.md#discordslashcommandusecase) / [コマンド実行仕様](../command-execution.md)
