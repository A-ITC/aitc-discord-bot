# AWSリソースの関係とシステム構成

```mermaid
flowchart LR
    Discord --> API[API Gateway] --> Intake[受付Lambda]
    Intake -->|Slash Commandは公開の仮応答| Discord
    Intake --> Object[ObjectTable]
    Intake -->|共通実行処理で最終返信| Discord
    Intake --> Master[MasterTable]
    Intake --> SSM[Parameter Store]
    Queue[SQS] --> Worker[コマンド処理Lambda]
    EventBridge[EventBridge Scheduler] --> Scheduler[定時起動Lambda]
    Scheduler --> Queue
    Scheduler --> Object
    Worker --> Object
    Worker --> Master[MasterTable]
    Worker --> SSM[Parameter Store]
    Worker --> Discord
```



`template.yaml`、`stateful.template.yaml` と `lambda/adapters/outbound/dynamodb/` のリポジトリ定義を図示しています。既定のBotリージョンは `ap-northeast-1`、環境はprodです。各LambdaはPython 3.13／arm64で、共通のZIPからデプロイします。

Lambdaのエントリーポイントは関数ごとに分離し、共通ZIPの `adapters/inbound/` へ次の3ファイルを配置します。

| Lambda | Handler | 役割 |
| --- | --- | --- |
| `InteractionsFunction` | `adapters.inbound.command_intake_handler.lambda_handler` | HTTP署名検証・仮応答・コマンド実行・最終返信 |
| `GatchaWorkerFunction` | `adapters.inbound.command_worker_handler.lambda_handler` | SQS経由の自動投稿・残存commandの互換実行 |
| `GatchaSchedulerFunction` | `adapters.inbound.command_scheduler_handler.lambda_handler` | 毎正時の対象判定とSQS投入 |

設定・AWSクライアント生成は `adapters/aws_runtime.py` と `composition.py` を共用します。ワーカーと定時起動のモジュール読み込みでは、HTTP受付用の公開鍵初期化を行いません。

HTTP受付では `parse_interaction` が次の数値を `adapters/shared/discord/` のValue Objectへ変換します。サブコマンドグループ内のオプションも再帰的に変換し、受付の振り分け・コマンド履歴・gatchaの引数解析で同じ型を使用します。

| 受信フィールド | Value Object |
| --- | --- |
| `interaction["type"]` | `InteractionType` |
| コマンドの `interaction["data"]["type"]` | `ApplicationCommandType` |
| コマンドの `options` 内の `type` | `CommandOptionType` |

各型は整数値を持つEnumで、異なる種類の同じ数値を区別します。bool・float・文字列・未定義値は検証エラーとなり、HTTP受付では400を返します。元の数値は `.value` で取得できます。受信オブジェクトを変換しても元の辞書は変更せず、応答のtypeや引数のvalue、resolved内のメッセージのtypeなどはこの変換の対象にしません。定義値はDiscord公式の [Interaction Type](https://docs.discord.com/developers/interactions/receiving-and-responding#interaction-type) と [Application Command／Option Type](https://docs.discord.com/developers/interactions/application-commands#application-command-types) に合わせています。

ObjectTableの6種のデータ操作は `adapters/outbound/dynamodb/` へ集約し、ワーカー処理と定時起動handlerに `GatchaRepositories` を渡します。MasterTableは別の `MemberMappingRepository` が担当します。各Repositoryがキーと条件式を管理し、実行処理はデータのIDと状態を使って操作します。

DynamoDBの論理IDは `ObjectTable`、テーブル名は `aitc-discord-bot-object-${Environment}` です。stateful側の `Environment` は `dev` / `prod` を受け取り、既定値は `prod` です。キーと保存項目、履歴内の実行状態については [DynamoDBデータ設計](../data-tables.md) を参照してください。

## 実行時の経路

1. Discordの署名付きInteractionをAPI Gateway HTTP APIの `POST /interactions` が受け、`InteractionsFunction` を呼び出します。受付Lambdaは署名・許可Guild・共通形式を検証します。全コマンドはAWS SDKの初期化前にCallback APIで「処理中」を通知し、その後履歴保存・共通実行処理・最終返信を行います。元のHTTPリクエストには本文なしの202を返します。

   受付時に `SLASH_COMMANDS_HISTORY` へ `QUEUED` を記録し、全コマンドとも共通実行処理で結果を更新します。手動抽選の投稿情報は `GATCHA_HISTORY` に分けて保存します。actionはcommand・sub_commandのmapです。
2. 受付はDiscordの階層と引数型を検証して名前を平坦化し、`DiscordSlashCommandUseCaseInput` へ変換します。`DiscordSlashCommandUseCase` が仮応答から最終返信までを管理し、共通サービスの `CommandExecutor` が `CommandExecutionInput` を受けてStrategyの引数・権限検証、claim、操作、通知を担当します。`GatchaQueueConsumer` は引き続きSQSをポーリングし、定時投稿と切替前の残存commandを同じ共通処理へ渡します。mailコマンドも同じUsecaseで受け付け、モーダル送信は `DiscordModalUseCase`、接続確認は `DiscordPingUseCase` へ振り分けます。[Usecaseごとの責務](../code-structure.md)
3. `GatchaHourlySchedule`（EventBridge Scheduler）はJSTの毎正時に `GatchaSchedulerFunction` を起動します。定時起動Lambdaは `CommandSchedulerUseCase` へ解析済み日時を渡し、`ObjectTable` の投稿設定からその時刻に該当する配信先ごとのジョブを、既存のSQSへ投入します。
4. ワーカーは `ObjectTable` に登録元ギルド別の作品と、投稿先・登録元・手動／自動ごとの投稿履歴（`GATCHA_HISTORY|...`）を読み書きします。コマンド履歴は別のキー種別（`SLASH_COMMANDS_HISTORY|...`）とし、ジョブの実行状態はそれぞれの履歴アイテムへ統合します。定時起動Lambdaは投稿設定の読取とSQS送信だけ、受付・ワーカーはObjectTableのGet/Query/Put/Update/Deleteを許可します。受付にはSQS送信権限・キューURLを持たせません。
5. 受付・ワーカーは必要なgatcha業務操作でのみParameter Store SecureStringからBot Tokenを復号取得します。ping・入力拒否・通知のみの再試行では取得しません。取得先は `BotTokenParameterName` で指定します。Token値をCloudFormationやLambda環境変数へ渡しません。
6. WebメンバーIDの逆引きはBot所有のMasterTableを `MemberMappingRepository` でGetItemして行います。Web APIやWeb側のDynamoDBへはアクセスしません。対応はCSV管理スクリプトで登録します。

関数物理名は `<StackName>-command-intake` / `<StackName>-command-worker` です。論理IDと永続リソースは維持します。[メッセージ・Strategy・段階的な移行仕様](../command-execution.md) を参照してください。

## CloudFormationが管理するリソース

`stateful.template.yaml` は `ObjectTable`、`MasterTable`、`GatchaQueue`、`GatchaDeadLetterQueue` を独立したstatefulスタックで管理し、4リソースとも削除・置換時はRetainします。`template.yaml` は残りのアプリリソースを管理します。SQSトリガーの `GatchaQueueConsumer` とIAMロールはアプリ側です。ロググループもアプリ側に置き、Retainを維持します。

| 図の要素 | 主な論理ID | 関係・役割 |
| --- | --- | --- |
| HTTP API | `HttpApi`、`Integration`、`InteractionsRoute`、`Stage`、`InvokePermission` | Discordから受付Lambdaを呼び出す。API GatewayからのLambda呼出権限を限定 |
| 受付Lambda | `InteractionsFunction` | 署名検証、全コマンドの先行Callback応答、コマンド実行、最終返信。Timeout 25秒（初回Callbackの期限は3秒のまま） |
| 定時起動 | `GatchaHourlySchedule`、`GatchaScheduleGroup`、`GatchaSchedulerFunction` | 1時間ごとに投稿枠を確認してキューへ投入 |
| ジョブキュー | `GatchaQueue`、`GatchaQueueConsumer` | 可視性90秒、保持15分、バッチ1件、部分バッチ失敗応答を使用 |
| 配信ワーカー | `GatchaWorkerFunction` | Discord API／CDN、DynamoDB、Token取得、メンバー逆引きを担当。Timeout 60秒 |
| 失敗キュー | `GatchaDeadLetterQueue` | 最大受信回数5回のRedrive先。保持14日。両キューはSSE有効 |
| 作品・設定・履歴 | `ObjectTable` | オンデマンド、暗号化、PITR有効。TTLなし、削除時Retain |
| メンバー対応表 | `MasterTable` | Discord IDからWebメンバーIDを取得。受付・ワーカーはGetItemのみ。登録・更新・削除は管理スクリプト |
| ログ | `AccessLogGroup`、`FunctionLogGroup`、`WorkerLogGroup`、`SchedulerLogGroup` | APIアクセスログと3つのLambdaログ。保持30日 |

図中のCloudWatchは4つのロググループをまとめた表現です。IAMアイコンも、実行主体へのロール付与と権限分離を示します。

## IAMロールの関係

| 論理ID | 実行主体 | 主な許可 |
| --- | --- | --- |
| `FunctionRole` | 受付Lambda | 自身のログ、ObjectTableのGet/Query/Put/Update/Delete、MasterTableのDISCORD#読取、対象SSMとSSM経由のKMS復号 |
| `SchedulerFunctionRole` | 定時起動Lambda | 自身のログ、投稿設定のQuery、SQSへの送信 |
| `WorkerRole` | 配信ワーカーLambda | 自身のログ、SQS受信・削除、ObjectTable読取・更新、指定SSMパラメーター取得、対応するKMS復号、MasterTableのGetItem |
| `GatchaScheduleRole` | EventBridge Scheduler | 定時起動Lambdaだけを呼び出す。信頼ポリシーを同じAWSアカウント・ScheduleGroupへ限定 |

## 再試行と重複制御

SQSの再配信によってワーカーの再試行を行います。自動投稿は予定時刻から5分を期限とし、再試行しても延長しません。送信結果が不明なら `UNKNOWN` にして再送を止めます。成功応答を保存済みの `DELIVERED` は、Discordへ再投稿せず履歴確定だけを再開します。

Schedulerによる起動失敗の再試行と、定時起動Lambdaの非同期再試行は、それぞれ最大2回・イベント期限300秒です。後者は `GatchaSchedulerRetry` で設定します。これらはSQSによる配信ワーカーの再試行とは別の設定です。詳細は [gatchaの実行・保存仕様](../gatcha.md#実行と保存) を参照してください。

## 既存リソースと別スタック

- **既存SSMパラメーターとKMSキー**：Botスタックはパラメーター名と取得権限を設定します。SecureStringの保存・更新は管理スクリプトで行います。
- **既存S3成果物バケット**：`ArtifactBucket` を指定してLambda ZIPを配置します。実行時の受付・配信経路ではS3を読みません。
- **aitc-web-infra**：WebのAPI Gateway、Web API Lambda、コンテンツテーブルは別スタックです。Botは既存のWebメンバーIDを対応表へ登録し、Webサイトへのプロフィールリンクを投稿します。
- **Discord／CDNと運用端末**：AWS境界の外側です。図ではDiscordの受付側とREST API／CDN側を分けて表示しています。

運用端末は `deploy-stateful.ps1` でstateful側の変更セットを作成・適用し、その完了後に `deploy.ps1` でZIPのS3アップロードとアプリ側の更新を行います。スタック間の接続はstateful出力からアプリのパラメーターへ渡す方式で、IAM・環境変数・イベントソースARNを設定します。statefulスタック名は `StatefulStackName`（省略時は `<StackName>-stateful`）です。コマンド登録は `sync-commands.ps1` による別の明示的操作です。

## 図とアイコン

SVGはアイコンを内包した単独ファイルで、拡大して表示できます。PNGはプレビュー用です。書式は `aitc-web-infra/docs/system-architecture.svg` に合わせています。

[アイコンの出典・ライセンス](architecture-icons/README.md) ／ [AWS Architecture Icons](https://aws.amazon.com/architecture/icons/)
