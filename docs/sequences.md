# コマンド実行のシーケンス

## 受付から最終返信まで

全Slash Commandとメッセージメニューは同じ受付Lambda呼び出しで処理します。

```mermaid
sequenceDiagram
    participant D as Discord
    participant H as 受付Lambda
    participant U as HandleCommandUseCase
    participant DB as DynamoDB
    participant E as CommandExecutionUseCase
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
    participant E as CommandExecutionUseCase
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

## 参照先

- [受付ユースケース](../lambda/application/usecases/handle_command_usecase.py)
- [共通実行管理](../lambda/application/usecases/command_execution_usecase.py)
- [共通入力変換](../lambda/adapters/inbound/discord/command_input.py)
- [SQSメッセージ仕様](message.md)
