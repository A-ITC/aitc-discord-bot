# gatchaコマンドのシーケンス

Slash Commandとメッセージのコンテキストメニューは `DiscordSlashCommandUseCase` で受け付けます。以下は入力・権限・実行状態が有効な場合を中心に記載します。入力拒否、重複受信、受付失敗、通知だけの再試行は [Usecaseのシーケンス](usecases.md#discordslashcommandusecase) を参照してください。

図中の ManagementAuthorization、SourceChannelService、WorkRegistrationService、WorkSelectionService は、共通関数をまとめたモジュールです。

## 手動抽選：gatcha draw

`/gatcha draw` は元の公開仮応答を作品の表示へ置き換えます。結果リンクの別通知や実行元チャンネルへの新規投稿は行いません。

```mermaid
sequenceDiagram
    actor User as 実行者
    participant D as Discord
    participant H as command_intake_handler
    participant U as DiscordSlashCommandUseCase
    participant E as CommandExecutor
    participant S as GatchaDrawStrategy
    participant R as 履歴・実行権・配信ロック
    participant L as DeliveryService
    participant WS as WorkSelectionService
    participant P as WorkPreparer
    participant C as 登録元・作品Repository
    User->>D: /gatcha draw
    D->>H: APPLICATION_COMMAND（Type 2）
    H->>H: 署名・実行元を検証し、引数を平坦化してDTO生成
    H->>U: execute(DiscordSlashCommandUseCaseInput)
    U->>D: Callback type 5（公開）
    U->>R: コマンド受付履歴をreceive
    U->>E: execute(CommandExecutionInput)
    E->>S: CommandPlanner経由で引数・登録元を検証
    E->>R: 配信履歴を確認してclaim
    E->>S: execute
    S->>L: ReplyDelivery経由で返信情報を加えてdeliver
    L->>R: MANUALの配信ロックを取得
    L->>WS: load_selection（MANUAL）
    WS->>C: 有効な登録元チャンネルと作品を取得
    WS->>R: 直近の配信成功履歴を取得
    WS-->>L: 配信ごとのWorkSelection
    loop 投稿成功まで候補を選び直す
        L->>WS: select_work（WorkSelection）
        WS-->>L: 選んだ作品
        L->>P: prepare
        P->>D: 元投稿・投稿者・添付を取得
        P->>P: WebメンバーIDを照合し、表示内容を準備
        P-->>L: PreparedWork、または準備できない理由
        opt 準備できた場合
            L->>C: 登録元と作品が現在も有効か再確認
        end
        alt 準備できない場合または登録解除済み
            L->>WS: exclude_work（今回の抽選から除外）
        else 配信可能
            L->>L: 実行期限と時間予算を確認
            L->>R: SENDING（元作品情報を保存）
            L->>D: 元の公開返信をPATCH（Components V2・添付）
            alt 編集成功
                D-->>L: 編集後のメッセージID
                L->>R: DELIVERED（投稿ID・投稿日時）
            else 作品の参照不能またはサイズ超過
                L->>R: prepare_again（SENDINGからRUNNINGへ）
                L->>WS: exclude_work（今回の抽選から除外）
            end
        end
        Note over WS,C: 削除を確認した場合だけWorkStore.disableで登録も無効化
    end
    L->>R: 配信ロックを解放
    L-->>E: 配信処理終了
    E->>R: SUCCESS、コマンド履歴へ状態を反映
    E-->>U: 実行終了
    U-->>H: DiscordSlashCommandUseCaseOutput
    H-->>D: 空のHTTP 202
    D-->>User: 作品を表示
```

[WorkSelectionService](../../lambda/application/services/work_selection_service.py) は、準備中と送信中のどちらで作品を除外した場合も、同じ `WorkSelection` に除外IDを記録します。削除確認で有効な作品が10件以下になると、次の抽選から直近の配信履歴による除外を解除します。候補が尽きると `select_work()` が `InvalidCommand` を送出し、`DeliveryService` が配信ロックを解放します。

Bot Tokenやメンバー対応表は必要になるまで取得を遅延します。候補が尽きた場合は元返信へ失敗理由を通知します。公開送信の結果が不明な場合はUNKNOWNとして自動再投稿を止めます。配信済みなら履歴確定だけを再開します。

## 登録元・タイマー・作品の管理

共通の引数・管理者権限の検証は実行権の取得前に行い、Discordへの照会や設定更新は実行権を取得してから行います。結果はコマンド履歴へ保存し、`ResultNotifier` で元返信を編集します。

| コマンド | Strategy | 主な操作 |
| --- | --- | --- |
| `/gatcha channel add` | `GatchaChannelAddStrategy` | 実行元チャンネルを登録元として有効化 |
| `/gatcha channel remove` | `GatchaChannelRemoveStrategy` | 実行元チャンネルの登録元設定を無効化 |
| `/gatcha timer config` | `GatchaTimerConfigStrategy` | 許可された投稿先・JSTの曜日と時刻を設定 |
| `/gatcha timer remove` | `GatchaTimerRemoveStrategy` | 指定サーバーの自動投稿を停止 |
| `gatcha register`（メッセージメニュー） | `GatchaRegisterStrategy` | 対象投稿を抽選対象として登録 |
| `gatcha remove`（メッセージメニュー） | `GatchaRemoveStrategy` | 対象作品を抽選対象から除外 |

```mermaid
sequenceDiagram
    actor User as 管理者
    participant D as Discord
    participant H as command_intake_handler
    participant U as DiscordSlashCommandUseCase
    participant E as CommandExecutor
    participant S as 選択されたGatchaStrategy
    participant A as ManagementAuthorization
    participant SC as SourceChannelService
    participant WR as WorkRegistrationService
    participant R as コマンド履歴・Execution
    participant C as 登録元・タイマー・作品Repository
    participant N as ResultNotifier
    User->>D: 管理コマンドまたはメッセージメニュー
    D->>H: APPLICATION_COMMAND（Type 2）
    H->>H: 署名・実行元を検証し、引数・対象IDをDTOへ変換
    H->>U: execute(DiscordSlashCommandUseCaseInput)
    U->>D: Callback type 5（Slashは公開、メニューは本人限定）
    U->>R: receive
    U->>E: execute(CommandExecutionInput)
    E->>S: CommandPlanner経由でvalidate
    S->>S: 登録元サーバーIDを解決
    S->>A: require_management（実行元・ロール一覧・管理対象サーバー）
    A-->>S: AITCサーバーの指定管理者であることを確認
    S->>S: 対象メッセージやタイマー設定などの操作条件を確認
    S-->>E: 検証済み引数（CommandPlanner経由）
    E->>R: 履歴確認・claim
    E->>S: execute
    alt channel add / channel remove
        S->>SC: set_source_channel_active（active=true / false）
        SC->>D: 実行元が登録元サーバーの通常テキストチャンネルか確認
        SC->>C: SourceStore.save（revision=Interaction ID）
        C-->>SC: 保存結果
        SC-->>S: 更新の適用を確認
    else timer config
        S->>D: 投稿先チャンネルと所属サーバーを確認
        S->>C: TimerStore.save（投稿先・登録元・JST枠を置換）
        C-->>S: 保存結果
    else timer remove
        S->>C: TimerStore.stop（指定サーバーの設定を停止）
        C-->>S: 保存結果
    else gatcha register
        S->>WR: register_work
        WR->>D: 実行元チャンネルの種別・所属を確認
        WR->>C: 登録元チャンネルが有効か確認
        WR->>D: 対象メッセージを取得し、ID・本文・添付を検証
        WR->>C: WorkStore.save（active=true、revision=Interaction ID）
        C-->>WR: 保存結果
        WR-->>S: 登録の適用を確認
    else gatcha remove
        S->>WR: remove_work
        WR->>D: 実行元チャンネルの種別・所属を確認
        WR->>C: WorkStore.find_by_id（保存済み作品を照合）
        WR->>C: WorkStore.save（active=false、revision=Interaction ID）
        C-->>WR: 保存結果
        WR-->>S: 解除の適用を確認
    end
    S-->>E: 操作結果の案内文
    E->>R: begin_notification（NOTIFYING）
    E->>N: send
    N->>R: 保存済みの結果を取得
    N->>D: 元返信をPATCH（メニューは本人限定）
    N->>R: complete_notification（SUCCESS）
    E-->>U: 実行終了
    U-->>H: DiscordSlashCommandUseCaseOutput
    H-->>D: 空のHTTP 202
    D-->>User: 設定・登録結果を表示
```

管理コマンド6件が [ManagementAuthorization](../../lambda/domain/services/management_authorization.py) の `require_management()` を呼びます。実行権を取得した後、[SourceChannelService](../../lambda/domain/services/source_channel_service.py) が登録元の追加・解除を、[WorkRegistrationService](../../lambda/domain/services/work_registration_service.py) が作品の登録・解除を担当します。作品の解除では、未登録でも解除の世代を保存します。

更新にはInteraction IDをrevisionとして渡し、古い操作による巻き戻しを防ぎます。権限・形式・登録状況などの検証に失敗した場合は、操作を適用せず失敗理由を保存して通知します。通知の再試行では設定更新や作品登録を再実行しません。

## 自動投稿：gatcha auto（内部ジョブ）

`gatcha auto` は利用者向けのSlash Commandではありません。`CommandSchedulerUseCase` が `kind=scheduled` を生成し、SQSワーカーが `CommandExecutor` と `DeliveryService` で配信します。

```mermaid
sequenceDiagram
    participant T as EventBridge Scheduler
    participant H as command_scheduler_handler
    participant U as CommandSchedulerUseCase
    participant G as gatcha_rules
    participant C as TimerRepository
    participant Q as SQS
    participant W as command_worker_handler
    participant E as CommandExecutor
    participant R as 配信履歴・実行権・配信ロック
    participant L as DeliveryService
    participant WS as WorkSelectionService
    participant P as WorkPreparer
    participant B as 登録元・作品Repository
    participant D as Discord
    T->>H: scheduled_time（毎正時）
    H->>H: scheduled_timestampで日時へ変換
    H->>U: execute(CommandSchedulerUseCaseInput)
    U->>G: scheduled_slot（予定日時）
    G-->>U: 正時を確認し、JSTの投稿枠を返す
    U->>U: 予定時刻から5分以内か確認
    U->>C: 有効タイマーを取得し、許可ギルド・JST枠を照合
    loop 対象の投稿先ごと
        U->>Q: kind=scheduled / gatcha auto / timer_version
    end
    U-->>H: CommandSchedulerUseCaseOutput
    H-->>T: 投入件数
    Q-->>W: SQSイベント（別のLambda呼び出し）
    W->>E: 本文検証後にexecute(CommandExecutionInput)
    E->>R: 配信履歴の確認・claim・期限確認
    E->>L: deliver
    L->>C: タイマーの有効状態・version・投稿先・登録元を再確認
    L->>R: AUTOの配信ロックを取得
    L->>WS: load_selection（AUTO）
    WS->>B: 有効な登録元チャンネルと作品を取得
    WS->>R: 直近の配信成功履歴を取得
    WS-->>L: 配信ごとのWorkSelection
    loop 投稿成功まで候補を選び直す
        L->>WS: select_work（WorkSelection）
        WS-->>L: 選んだ作品
        L->>P: prepare
        P-->>L: PreparedWork、または準備できない理由
        opt 準備できた場合
            L->>B: 登録元と作品が現在も有効か再確認
        end
        alt 準備できない場合または登録解除済み
            L->>WS: exclude_work（今回の抽選から除外）
        else 配信可能
            L->>C: 送信前にタイマーを再確認
            L->>L: 実行期限と時間予算を確認
            L->>R: SENDING
            L->>D: 投稿先チャンネルへ新規メッセージをPOST
            alt 投稿成功
                D-->>L: 投稿ID
                L->>R: DELIVERED
            else 作品の参照不能またはサイズ超過
                L->>R: prepare_again（SENDINGからRUNNINGへ）
                L->>WS: exclude_work（今回の抽選から除外）
            end
        end
        Note over WS,B: 削除を確認した場合だけWorkStore.disableで登録も無効化
    end
    L->>R: 配信ロックを解放
    L-->>E: 配信処理終了
    E->>R: SUCCESS
    E-->>W: 実行終了
    W-->>Q: 成功レコードをbatchItemFailuresへ含めず返却
```

[定時起動のシーケンス](usecases.md#commandschedulerusecase) に正時以外・実行窓外の分岐を示します。自動投稿は、引き直すたびに送信直前のタイマーと期限を確認します。タイマー変更・許可外サーバーはスキップし、期限切れは投稿しません。再試行可能な失敗はSQSの部分失敗として返し、公開投稿の成否不明はUNKNOWNで再送を止めます。自動投稿ではInteractionへのCallbackや元返信のPATCHは行いません。

[gatchaの仕様](../gatcha.md) / [Usecaseのシーケンス](usecases.md) / [シーケンス一覧](README.md)
