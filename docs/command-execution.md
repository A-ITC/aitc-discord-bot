# 全コマンドの受付・実行と移行

issue #12の現行仕様です。`/ping`、`/gatcha`、メッセージメニューの `gatcha register/remove` と未対応コマンドを、同じ受付 → SQS → ワーカーの経路で処理します。Discordの疎通用PING（Interaction type 1）だけは受付で即時に `{"type":1}` を返します。

## 受付と時間制限

`command-intake` は署名、Application ID、許可ギルド、サーバー実行コンテキスト、ID・Token・入力の共通形式を検証します。管理者ロールやgatchaの曜日・時刻の解釈は行いません。最初にCallback APIへ `{"type":5,"data":{"flags":64}}` を送信し、その成功後にAWS SDK初期化、SLASH_COMMANDS_HISTORYの受付保存、SQSへの1件の送信を行います。元のHTTPリクエストには空の202を返します。

pingにも既存と同じSQSの3秒遅延を適用します。Bot Tokenは不要で、初回Callbackの通信タイムアウトは2秒です。Discordは初回応答を3秒以内に要求し、Interaction Tokenは15分有効です。[Discord公式仕様](https://docs.discord.com/developers/interactions/receiving-and-responding#interaction-callback)

実処理の期限は受付時刻とInteraction生成時刻の早い方から840秒です。通知だけの再試行は同じ基準から890秒までとし、残り10秒を通信・状態保存用に残します。期限後の未実行ジョブは実処理せず、可能なら本人に期限切れを通知してEXPIREDへ進みます。通知期限後は通知を打ち切り、保存済みの業務結果（SUCCESS / FAILED / EXPIRED）と `result=notification_expired` を確定します。自動投稿の実行期限は従来どおり予定時刻から300秒です。

| 障害・拒否 | 表示と履歴 |
| --- | --- |
| 共通形式・署名・実行先が不正 | HTTPで拒否。Callback・履歴・SQSへの書き込みなし |
| Callback失敗・結果不明 | 受付を中止し、履歴・SQSへ進まない |
| 仮応答後の履歴保存失敗 | 「受付処理に失敗」。可能ならFAILED、投入しない |
| SQS送信失敗・結果不明 | 「処理が続く可能性」。可能ならRETRY、ワーカーの実行を許容 |
| ロール・コマンド固有引数が不正 | ワーカーでFAILEDを記録し、本人向け仮応答を編集。業務操作なし |
| 未対応コマンド | ワーカーでFAILED / unsupported_command、本人に利用不可を通知 |
| 通知結果不明 | NOTIFYINGの同じ通知だけを再試行。業務操作を再実行しない |

受付エラーの保存はRUNNING・SENDING・NOTIFYING・DELIVERED・終端状態を上書きしません。Callbackと永続化を一括確定することはできないため、その間の強制停止では処理中表示だけが残り得ます。`stage=acknowledged`、`stage=queued` と履歴を照合します。ログには例外型・数値ステータスなどだけを記録します。

## メッセージの契約

`commands/messages.py` が抽出・JSON送信用の数値化・受信時検証を担当します。

| フィールド | 形式 |
| --- | --- |
| version / kind | 新コマンドは `1` / `command`。新しい自動投稿は `1` / `scheduled` |
| id / timestamp | Interaction IDと、そのIDから復元したepochミリ秒の生成時刻 |
| guild_id / channel_id | 実行先のID |
| application_id / token | 本人向け応答の編集先。履歴・ログには保存しない |
| roles | 実行時のロールID一覧。履歴・ログには保存しない |
| created_at / deadline | 秒単位の受付時刻と実行期限 |
| data | コマンド種別・名前・optionsの階層・必要時のtarget_id |

`data.type` はApplicationCommandType、`options[].type` はCommandOptionTypeとして別々に検証します。通常引数のname・type・valueを維持し、`resolved`、ユーザープロフィール、投稿本文などは抽出しません。gatcha固有の登録元・slots・業務引数を共通メッセージの必須項目にしません。

例えばchannel addは `data.name=gatcha → options[type=2,name=channel] → options[type=1,name=add]` です。timer configもその配下にguild/channel/day/hour/serverの元のname・type・valueを保持します。曜日から数値のslotsへの変換はGatchaTimerConfigStrategy側で行います。

旧gatchaジョブはversion/kindがない形式として引き続き検証します。ワーカー入口の互換変換だけが旧actionの空白区切りパスを階層へ変換します。新形式の振り分けにはactionを使用しません。自動投稿は利用者コマンドから分離し、timer_versionと予定時刻を維持します。

## Strategyと共通実行管理

`bootstrap.command_dispatcher()` が唯一の対応表・依存構築箇所です。

Strategyは基底クラスを含めて1クラス1ファイルで定義します。共通契約は `commands/strategy.py`、共通分岐は `commands/branch_strategy.py`、pingは `commands/ping_strategy.py`、gatchaの各クラスは `gatcha/strategies/<クラス名のsnake_case>.py` に配置します。Dispatcherは `commands/dispatcher.py`、共有コンテキストと実行計画は `commands/context.py` に分離します。

```text
CommandDispatcher
├─ PingStrategy
└─ GatchaStrategy
   ├─ GatchaDrawStrategy
   ├─ GatchaChannelGroupStrategy
   │  ├─ GatchaChannelAddStrategy
   │  └─ GatchaChannelRemoveStrategy
   ├─ GatchaTimerGroupStrategy
   │  ├─ GatchaTimerConfigStrategy
   │  └─ GatchaTimerRemoveStrategy
   ├─ GatchaRegisterStrategy
   └─ GatchaRemoveStrategy
```

共通契約 `Strategy.execute(CommandContext) -> ExecutionPlan` は外部I/Oなしで直下のStrategyへ委譲し、末端で引数と権限を検証して業務操作を計画します。ExecutionPlanは、検証済み業務ジョブ・実行コールバックrun・公開投稿の有無を持ちます。選択数、グループとサブコマンドの種別、余分な階層を各段階で検証します。コンテキストメニューは元のdataを保持したまま共通変換でgatcha → register/removeへ正規化し、同じ末端Strategyへ渡します。

`commands/service.py` が計画に対して一度だけリースを取得し、runを呼び、例外処理・期限・履歴・通知を管理します。Strategy階層ごとに履歴やリース、メッセージを生成しません。従来のManagementServiceの平坦な分岐は削除し、末端Strategyから既存subcommandsの業務操作を呼び出します。GatchaDrawStrategyと自動投稿は同じDeliveryServiceを使います。

pingは管理権限・gatcha設定・SSM・MasterTableを必要とせず、SLASH_COMMANDS_HISTORYだけでQUEUED → RUNNING → NOTIFYING → SUCCESSと進みます。gatchaの入力・権限エラーもコマンド履歴だけを使います。検証済みdrawは従来のGATCHA_HISTORYで配信状態を管理し、結果をコマンド履歴にも反映します。公開送信のSENDING → DELIVERED、結果不明時のUNKNOWN、通知だけの再試行は維持します。

## 既存環境への段階的な導入

新規環境は通常の `deploy-stateful.ps1` → `deploy.ps1` で導入できます。既存環境では、受付を切り替える前に互換ワーカーを適用します。以下のCLIには対象の `--profile` と `--region` を指定してください。実環境の変更は変更セットの確認・適用操作として実施します。

1. 現在のアプリのテンプレート、パラメーター（特にArtifactBucket/ArtifactKey）、Outputs、物理ID、イベントソースマッピングUUIDを保存します。`cloudformation get-template --template-stage Original` のTemplateBodyを `dist/before-command-template.yaml` へ保存します。`describe-stacks` のParametersから、更新時に渡すUsePreviousValueのパラメーターファイルも用意します。
2. テスト・ビルド・ZIP検証を実行し、新ZIPを既存ArtifactBucketへアップロードします。通常のdeploy.ps1で作った変更セットはこの時点では適用しません。
3. **現在稼働中のテンプレート**から、ワーカーのCodeとHandlerだけを変更した中間テンプレートを作ります。関数物理名、受付のCode/Handler、Scheduler、ログ、SQS・DynamoDBを変えません。

   ```powershell
   uv run --no-project --python 3.13 --with-requirements requirements-dev.txt python scripts/prepare-command-migration.py --mode worker-first --template dist/before-command-template.yaml --bucket <ZIPのバケット> --key <新ZIPのキー> --output dist/command-worker-first.json
   uv run --no-project --python 3.13 --with-requirements requirements-dev.txt cfn-lint dist/command-worker-first.json
   aws cloudformation create-change-set --stack-name <StackName> --change-set-name command-worker-first --change-set-type UPDATE --template-body file://dist/command-worker-first.json --parameters file://dist/use-previous-parameters.json --capabilities CAPABILITY_IAM
   aws cloudformation describe-change-set --stack-name <StackName> --change-set-name command-worker-first
   aws cloudformation execute-change-set --stack-name <StackName> --change-set-name command-worker-first
   aws cloudformation wait stack-update-complete --stack-name <StackName>
   ```

4. 旧受付からのgatcha実行と自動投稿、通知・重複排除、DLQ・エラーログを確認します。中間更新時はHandlerとCodeの更新間に一時的な失敗があり得ますが、SQS再配信で互換ワーカーへ戻ります。
5. `deploy.ps1` で新たに最終変更セットを作成します。InteractionsFunctionとGatchaWorkerFunction、対応ロググループは論理IDを維持し、物理名を `-command-intake` / `-command-worker` へ変更します。FunctionName変更は置換です。[AWS仕様](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-lambda-function.html#cfn-lambda-function-functionname)
6. API Integration、InvokePermission、GatchaQueueConsumerが置換後の関数を参照し、IAMログ出力先とOutputsが新ログ・新関数を指すことを変更セットで確認します。旧LambdaログはRetainされます。statefulスタックの変更は不要です。適用して完了を待ち、一般メンバーのping/draw、管理コマンド、コンテキストメニューを確認します。pingのPongはSQS処理後に本人だけへ表示されます。

## 切り戻し

新形式が通常キュー・処理中・DLQに残っている間は、ワーカーをissue #12以前へ戻しません。最終更新の失敗によるCloudFormation自動ロールバックは、先に適用した互換ワーカーへ戻る構成です。

稼働中の問題ではまず**受付だけ**旧実装に戻し、互換ワーカーを維持します。現在の稼働テンプレートを保存し、次を実行します。bucket/keyは更新前に保存した**旧ZIPの実値**です。旧テンプレートのRefを新しいパラメーターで解決しないよう、生成ツールがCodeを実値で固定します。

```powershell
uv run --no-project --python 3.13 --with-requirements requirements-dev.txt python scripts/prepare-command-migration.py --mode rollback-intake --template dist/current-command-template.yaml --previous dist/before-command-template.yaml --bucket <旧ZIPのバケット> --key <旧ZIPのキー> --output dist/rollback-command-intake.json
```

生成テンプレートをlintし、中間導入と同じ方法で現在のパラメーターを維持したUPDATE変更セットをレビュー・適用します。受付のCode/Handlerだけを戻し、新しい物理名とログ、ワーカーは維持します。Retain済み旧ロググループの名前を再作成しません。旧受付から送られる従来ジョブと残存する新形式を互換ワーカーで処理できます。

ワーカーも旧版に戻す必要がある場合は、メンテナンス時間を確保し、新規受付・Schedulerを止め、通常キューの可視・不可視・遅延メッセージをゼロにし、RUNNING/NOTIFYING/SENDINGを照合します。DLQの新形式は互換ワーカーで処理するか隔離して保持し、旧ワーカーへredriveしません。新形式の残存がなく通知が完了したことを確認してから旧ワーカーへ戻します。UNKNOWNや完了履歴をリセットせず、DynamoDB・SQSの置換・削除は行いません。
