# 全コマンドの受付・実行と移行

issue #12の実行契約と、issue #19・2026-12-12の設計合意を反映した現行仕様です。`/ping`、`/gatcha`、メッセージメニューの `gatcha register/remove` と未対応コマンドを、同じ受付 → SQS → ワーカーの経路で処理します。Discordの疎通用PING（Interaction type 1）だけは受付で即時に `{"type":1}` を返します。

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

受付エラーの保存はRUNNING・SENDING・NOTIFYING・DELIVERED・終端状態を上書きしません。Callbackと永続化を一括確定することはできないため、その間の強制停止では処理中表示だけが残り得ます。受付のHTTP結果、投入失敗のstage、および履歴を照合します。ログには例外型・数値ステータスなどだけを記録します。

## メッセージの契約

`adapters/inbound/sqs/messages.py` が抽出・JSON送信用の数値化・受信時検証を担当します。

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

旧gatchaジョブはversion/kindがない形式として引き続き検証します。ワーカー入口で旧actionとargsをフラットなCommandへ変換します。新形式も同じ入口でdata階層から変換し、SQS上の形式は維持します。新形式の振り分けにはactionを使用しません。自動投稿は利用者コマンドから分離し、timer_versionと予定時刻を維持します。

## Strategyと共通実行管理

`composition.command_dispatcher()` が次の完全一致の対応表を生成します。すべての Strategy は `domain/strategies/` の同じ階層に置きます。

| name | Strategy |
| --- | --- |
| ping | PingStrategy |
| gatcha draw | GatchaDrawStrategy |
| gatcha channel add | GatchaChannelAddStrategy |
| gatcha channel remove | GatchaChannelRemoveStrategy |
| gatcha timer config | GatchaTimerConfigStrategy |
| gatcha timer remove | GatchaTimerRemoveStrategy |
| gatcha register | GatchaRegisterStrategy |
| gatcha remove | GatchaRemoveStrategy |

ワーカーの受信境界で、コマンド名・グループ名・サブコマンド名を空白で結合した `name` と、引数名から値への `options` map を持つ Domain の `Command` に変換します。SQS 上では元の階層を保持し、受付ではフラット化しません。変換時は選択数・階層・重複引数名・Discordの型タグと値の整合性を確認します。重複引数を辞書で上書きしたり、空白・大文字小文字を補正して別名を受理したりしません。

値の意味は各 Strategy が検証します。例えば曜日が文字列であっても未対応値なら拒否し、hourは整数の0〜23のみを許可します。boolや文字列から整数への暗黙変換は行いません。メッセージメニューは `target_id` を `options["message_id"]` へ変換し、メニュー由来という情報を安全な実行コンテキストへ渡します。Slash Command からの register/remove は引き続き拒否します。

`CommandDispatcher.select(name)` が完全一致で Strategy を選びます。`CommandPlanner` は `validate` を呼んで `ExecutionPlan` を組み立て、`CommandWorkerUseCase` が一度だけリースを取得して実行します。Strategyは生のDiscordコマンド辞書・Token・Application ID・SQS形式を受け取りません。各 Strategy が自身の具体的な操作を定義し、汎用Leaf/Branchや別のSubcommand実装へ実行関数を注入しません。GatchaDrawStrategyと自動投稿は同じDeliveryServiceを共有します。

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
