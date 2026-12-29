# AITC Discord Bot

`/mail send` でAITCへの問い合わせモーダルを開き、Bot共通の窓口へ送信できます。`/mail config` はAITCの指定管理者が送信先を設定します。結果の案内は本人限定です。[mailの仕様・設定・障害時の扱い](docs/mail.md)を参照してください。以下の公開返信・共通実行処理・コマンド履歴の説明はmail以外のコマンドが対象です。mailコマンドも `DiscordSlashCommandUseCase` で受け付け、問い合わせの業務Serviceと専用の送信履歴を使います。

指定したDiscordサーバーの `/ping`、`/zako`、`/homeru`、`/gatcha` を、API Gateway HTTP APIとPython 3.13／arm64 Lambdaで処理します。Slash Commandは成功・エラーともコマンドへの公開返信で返します。`/ping` は `Pong!`、`/zako` はランダムな文と画像、`/homeru` はランダムなほめ言葉、`/gatcha draw` は選択した登録元の作品を返信に表示します。登録元の選択肢は現在AITCのみです。CloudFormationとPowerShellで管理します。

AITCサーバーでは月替わりと周年を自動投稿できます。`/scheduled_post` は指定管理者向けの確認用コマンドで、実行したチャンネルに投稿し、結果を実行者に案内します。[月替わり・周年投稿の設定と確認](docs/commands/scheduled_post.md)

[設計書](docs/design.md) に構成、署名検証、権限、移行と受入条件をまとめています。署名検証は既存の `aitc-auth-api` と同じ `cryptography==50.0.2` の Ed25519 を使用します。受付Lambdaは署名・共通形式を検証し、仮応答を送ってから履歴保存・共通実行処理・最終返信を行います。Slash Commandは公開の「処理中」表示を結果に置き換え、メッセージメニューの応答は本人向けです。pingのPongも受付Lambda内の共通実行処理で生成します。受付とワーカーはDynamoDBで登録元ギルド別の作品・設定と、実行状態を統合した履歴を管理し、Parameter Storeから取得したBot TokenでDiscord APIを呼びます。定時投稿は1時間ごとのEventBridge Schedulerで起動します。

[gatchaの仕様・コマンド・導入手順](docs/gatcha.md) に、管理者ロール、登録元チャンネル、JSTの投稿枠、Bot所有のメンバー対応表、失敗時の扱いをまとめています。

[zakoの仕様・画像準備・導入手順](docs/zako.md) に、90%／10%の抽選、Components V2の横並び表示、返答文の保存と送信時の画像選択をまとめています。ビルド前に `image/zako/typeA/` へ画像を1枚以上、`image/zako/typeB/thumbnail.png` へ固定画像を配置してください。不足時はビルドを停止します。

[homeruの仕様・導入手順](docs/homeru.md) に、13種類のほめ言葉の均等抽選と、本文だけの公開返信をまとめています。

[新規環境へのデプロイ手順](docs/new-environment-deployment.md) に、Discord・AWSの準備、環境別設定、2つのスタックの作成、コマンド登録と初期データの登録を順にまとめています。

[DynamoDBデータ設計](docs/data-tables.md) に、ObjectTableの6種類のデータとMasterTableのメンバー対応表、キー・属性・JSON例、履歴内の実行状態、保持方針をまとめています。[対応表の管理手順](docs/member-mappings.md) からCSV登録・更新・削除を行います。

## システム構成

```mermaid
flowchart LR
    Discord --> API[API Gateway] --> Intake[受付Lambda]
    Intake -->|仮応答: Slash Commandは公開| Discord
    Intake -->|共通実行処理で最終返信| Discord
    Intake --> Master[MasterTable]
    Intake --> SSM[Parameter Store]
    Queue[SQS] --> Worker[コマンド処理Lambda]
    Intake --> Object[ObjectTable]
    Scheduler[定時起動Lambda] --> Queue
    Scheduler --> Object
    Worker --> Object
    Worker --> Master[MasterTable: Discord IDとWebメンバーID]
    Worker --> SSM[Parameter Store]
    Worker --> Discord
```

[AWSリソースの関係と管理範囲](docs/architecture/system-architecture.md)

Lambdaのhandlerは `command_intake_handler.py`（HTTP受付）、`command_worker_handler.py`（SQS処理）、`command_scheduler_handler.py`（定時起動）に分け、各ファイルの `lambda_handler` を呼び出します。3ファイルは `lambda/adapters/inbound/` に置き、`adapters/`・`application/`・`domain/`・`ports/` と `composition.py` を同じZIPへ梱包します。

DynamoDBへの読み書きは `lambda/adapters/outbound/dynamodb/` の種別別Repositoryが担当します。`aitc-web-infra` の構成を参考に、共通の `DynamoRepository` と、登録元・作品・自動投稿設定・投稿履歴・コマンド履歴・配信ロックの6つのRepositoryへ分けています。実行処理には `GatchaRepositories` を渡します。

受付・ワーカーのメンバーIDの逆引きは `MemberMappingRepository` が別テーブルの `MasterTable` を直接参照します。Web側の逆引きAPI・API ID・SigV4呼び出しは使用しません。

## コード構成

[全コマンドの実行仕様・既存環境への段階導入・切り戻し](docs/command-execution.md) にissue #12のキュー形式・期限・Lambda置換手順と、issue #19に対応するフラットなStrategyをまとめています。

[コードの責務と変更の進め方](docs/code-structure.md) に、入力変換・依存注入・ジョブ型・状態遷移・配信準備・通知再試行の境界をまとめています。

Usecaseは `DiscordPingUseCase`（Type 1）、`DiscordSlashCommandUseCase`（Type 2。コンテキストメニューを含む）、`DiscordModalUseCase`（Type 5）、`CommandSchedulerUseCase`（定時起動）の4つです。各DTOはクラス名に `Input`・`Output` を付け、`<usecase名>_dto.py` に配置します。Type 3・4は未対応です。[Usecaseごとの受信・返信](docs/sequences/usecases.md) と [各コマンドのシーケンス](docs/sequences/README.md) に処理の流れをまとめています。

## ローカル検証

PowerShell 7.4 以降、uv、Python 3.13 を使います。AWS CLI v2 はデプロイと Discord コマンド管理で必要です。

```powershell
.\scripts\test.ps1
.\scripts\build.ps1
```

テストは実際の Ed25519 署名と、AWS・Discord 呼び出しのモックを使います。AWS や Discord の実環境を変更しません。ビルドは固定した Linux arm64 向けの依存を使い、`dist/lambda-<SHA256>.zip` を出力します。ZIP の配置・ネイティブライブラリ・固定バージョンは次のコマンドで確認できます。

```powershell
uv run --no-project --python 3.13 python .\tests\scripts\check_artifact.py <ZIPのパス>
```

Python の静的チェックと整形チェックは `scripts/test.ps1` で実行します。リポジトリ直下で次のコマンドを実行すると、個別にチェックできます。

```powershell
uv run --no-project --python 3.13 --with-requirements requirements-dev.txt ruff check .
uv run --no-project --python 3.13 --with-requirements requirements-dev.txt ruff format --check .
```

Python ファイルを整形するときは、`ruff format --check .` の `--check` を外して実行します。

## 本番の設定

`config/prod.example.json` を `config/prod.json` にコピーし、値を設定します。実値ファイルは Git の対象外です。Application ID、公開鍵、Guild ID は Developer Portal と Discord から取得します。ID は JSON の文字列として入力してください。

`ArtifactBucket` は同一リージョンの既存 S3 バケットを指定します。`AllowedGuildIds` はコマンドの登録先と Lambda の許可先で共用します。旧 Bot の導入先のうち Bot の所属一覧から取得できないギルドがある場合は、追加設定 `LegacyGuildIds` に全 ID を列挙します。

`StackName` はAPI・Lambda・Schedulerを管理するアプリスタック、`StatefulStackName` はDynamoDB・SQSを管理する独立スタックです。`StatefulStackName` を省略すると `<StackName>-stateful` を使います。両スタックは同じAWSアカウント・リージョンで、別の名前を指定します。

`Environment` は `dev` または `prod` を指定します。省略時は `prod` です。statefulデプロイ時に同名のCloudFormationパラメーターへ渡し、テーブル名を `aitc-discord-bot-object-dev` / `aitc-discord-bot-object-prod` に切り替えます。dev環境を用意する場合は別の設定ファイルを作り、`Environment: dev` と専用の `StackName` / `StatefulStackName` を指定します。

AWS CLI の対象プロファイルでログインし、Token を扱う前に CLI 履歴を無効にします。

```powershell
aws configure set cli_history disabled --profile <プロファイル>
.\scripts\save-bot-token.ps1
```

Token は非表示入力で受け取り、アクセスを現在のユーザーに限定した一時ディレクトリ経由で Parameter Store の SecureString に保存します。AWS CLI の引数・CloudFormation・Lambda・Git には Token の値を渡しません。既存のパラメーターがある場合は上書きします。

一時ディレクトリの ACL を読み直して確認できない環境では、Token をファイルへ書く前に停止します。その場合は、Windows の通常の PowerShell セッションで実行してください。管理スクリプトの自動テストでは ACL 操作もモックし、確認失敗時の停止と後片付けを検証します。

## 手動デプロイ

`stateful.template.yaml` がObjectTable・MasterTable・通常キュー・DLQを、`template.yaml` がAPI・Lambda・IAM・Scheduler・ログ・SQSトリガーを管理します。アプリ更新時は [現行メッセージ契約の更新手順](docs/command-execution.md#既存環境への段階的な導入) を参照してください。初回はstateful側の変更セットを作成し、内容を確認して適用します。既存のstatefulスタックへMasterTableを追加する場合も、stateful側を先に更新してからアプリ側を更新します。

```powershell
.\scripts\deploy-stateful.ps1
.\scripts\deploy-stateful.ps1 -ExecuteChangeSet <stateful側の変更セット名>
```

stateful側はテンプレートを検証して変更セットを作成し、LambdaのビルドやS3へのZIPアップロードは行いません。DynamoDBと両SQSキューは、スタック削除・リソース置換時にRetainします。既に旧アプリスタックで作成済みのリソースがある場合は、先に下記の移管手順を使います。

statefulスタックの適用完了後、アプリ側のテスト・Linux arm64 ビルド・成果物のアップロード・変更セット作成を行います。AWS アカウント、リージョン、対象スタック、変更内容を表示します。

```powershell
.\scripts\deploy.ps1
```

表示された変更セットを確認し、その名前を指定して適用します。同じ変更セットを実行するため、レビュー後にコードを再ビルドして入れ替えることはありません。

```powershell
.\scripts\deploy.ps1 -ExecuteChangeSet <表示された変更セット名>
```

完了まで待機して Outputs を表示します。初回作成用の変更セットはスタックを `REVIEW_IN_PROGRESS` の状態にするため、適用が終わるまでは同じ変更セットを使います。初回適用が失敗して `ROLLBACK_COMPLETE` になった場合は、スタックイベントを調べて復旧方針を決めます。

アプリ側はstatefulスタックの `MasterTableName`、`MasterTableArn`、`GatchaTableName`、`GatchaTableArn`、`GatchaQueueUrl`、`GatchaQueueArn`、`GatchaDeadLetterQueueUrl` を読み、CloudFormationパラメーターへ渡します。適用時も現在の出力と変更セットの値を照合します。statefulスタックが未適用・更新中、または必要な出力が不足している場合は停止します。通常のコード更新ではアプリ側だけをデプロイできます。

全コマンドは受付Lambda内で直接実行します。定時投稿と切替前の残存commandはSQSワーカーで処理し、共通の実行管理・履歴・claimを使います。command decoderは維持し、テーブル・キュー・関数の論理ID・物理名は変更しません。移行・切り戻しとcold/warm計測は [実行仕様](docs/command-execution.md) を参照してください。

通常のデプロイは Discord 側の Endpoint URL・コマンド・旧 Bot のプロセスを変更しません。更新時の旧テンプレートと旧パラメーターは、アプリ側が `dist/deploy-<ID>/previous-*`、stateful側が `dist/deploy-stateful-<ID>/previous-*` に保存します。以前の ZIP も保持するため、障害時はこれらを使って CloudFormation から前の構成へ戻します。ロググループはスタック削除後も保持します。

### 既存スタックからstatefulリソースを移管する場合

テンプレートを分けるだけでは、既存リソースの所属スタックは移りません。既存の固定名テーブルがある状態でstatefulスタックを通常のCREATEで作成すると名前が競合します。既存リソースを引き継ぐ場合は、[AWSのスタック間移動手順](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/refactor-stacks.html) に沿って移管します。

1. 現在のテンプレート・パラメーター・物理ID・出力を保存し、移管元のDynamoDBと両SQSキューに `DeletionPolicy: Retain` と `UpdateReplacePolicy: Retain` を設定して先に適用します。旧テンプレートのSQSにはRetainがないため、この更新を省略しません。
2. アプリ側の新テンプレートへ既存のテーブル名・ARN・キューURL・ARNを直接パラメーターとして指定し、CloudFormationの変更セットでリソースをRetainして移管元スタックから切り離します。この段階はstateful出力がまだ存在しないため、出力を必須とする `deploy.ps1` ではなくCloudFormation CLIまたはコンソールで行います。
3. IMPORT専用にMasterTableとそのOutputsを除いたテンプレートを用意し、既存物理IDを使ったIMPORT変更セットで、切り離した3リソースをstatefulスタックへ取り込みます。リソースの識別項目は `cloudformation get-template-summary` で確認します。
4. IMPORT完了後、通常の `deploy-stateful.ps1` で現行テンプレートへ更新し、MasterTableを新規追加します。その後 `deploy.ps1` が7つのstateful出力を取得してアプリを更新できます。

これらのスクリプトは既存リソースの自動移管・削除を実行しません。旧一体型テンプレートへの切り戻しでも、stateful側が管理する同じリソースをアプリ側へ重複作成しないようにしてください。

## 旧 Bot の切り替え

この節は初期 `/ping` 移行時の手順です。gatcha導入後の更新・復旧は [gatchaの運用手順](docs/gatcha.md#導入更新) に従います。

1. 旧プロセスを停止・再起動できることと旧成果物を確認し、メンテナンス時間を確保します。
2. 全導入先のギルドと既存 Endpoint URL を確認し、登録済みのコマンドと権限をバックアップします。コマンド専用のインストール先は手動でも棚卸しし、必要なら `LegacyGuildIds` を追加して新しいバックアップを取ります。

   ```powershell
   .\scripts\migrate-commands.ps1 -Mode Backup -BackupPath .\backups\before-serverless.json
   ```

3. 旧プロセスと自動再起動を停止し、Developer Portal の Interactions Endpoint URL に Outputs の `InteractionsEndpointUrl` を保存します。署名付き PING の検証に成功することを確認します。
4. バックアップした削除対象と全導入先を確認してから、旧コマンドを廃止します。適用操作には確認プロンプトがあります。

   ```powershell
   .\scripts\migrate-commands.ps1 -Mode Apply -BackupPath .\backups\before-serverless.json -ConfirmGuildInventory
   .\scripts\sync-commands.ps1
   ```

5. 全許可ギルドで一般メンバーの `/ping` を確認します。別メンバーからもコマンドへの返信が見えること、旧コマンドが残っていないこと、初回起動を含む応答期限を確認します。初期版の [受入条件](docs/design.md#実環境での受入条件) の本人限定表示は、現在は公開返信に置き換えています。

移行中の削除記録はバックアップ横の `.state.json` に保存されます。通信切断後は同じバックアップで `Apply` を再実行できます。バックアップ後にコマンド・権限・導入先が変わっていれば停止します。新しい `/ping` の登録は旧コマンドの削除が完了してから実行してください。

切り戻す場合はバックアップの定義を復元します。

```powershell
.\scripts\migrate-commands.ps1 -Mode Restore -BackupPath .\backups\before-serverless.json -ConfirmGuildInventory
```

この操作は新しい `/ping` を除去して旧コマンドの定義を再登録します。無関係なコマンドが追加・変更されていれば停止します。コマンド ID は変わるため、サーバー管理者がバックアップをもとに権限の上書きを Discord の連携サービス設定で再設定します。旧 Endpoint URL の復元または解除と旧プロセスの再起動も手動で行います。

## 運用確認

[ログと障害調査手順](docs/diagnostics.md)に、標準Loggerの説明・例外本文・トレースバックを使う検索例と、UNKNOWN・通知期限切れ・DLQ・定時投入失敗の調査方法をまとめています。

SQSから実行する内容は、ワーカーのINFOログ `SQS message execution started` の `sqs_body` で確認できます。検証済みの本文を記録し、Interaction Tokenは伏せます。[SQS本文の検索例](docs/diagnostics.md#実行するsqs本文を確認する)

API と Lambda のログ保持期間は 30 日です。Lambdaが付与するrequestId、完了ログと例外トレースを使い、CloudWatch の Errors・Throttles・Duration・API Latency を確認します。Discord通信の例外は秘密情報を含まない固定理由へ変換し、発生位置と安全化した原因チェーンを記録します。自動投稿は各処理の終了時に保存済みの業務状態・理由・再試行の要否を記録します。受信イベントやToken等をログへ一括で渡す処理は設けません。

初期版はオンデマンドで、外部への自動通知はありません。初回起動を含めて API の応答時間 2.5 秒未満を内部目標とし、Discord の 3 秒の初回応答期限を実クライアントで確認します。期限を満たさない場合は移行を完了せず、構成を見直します。Gateway に接続しないため、Bot のオンライン表示を稼働判定に使用しません。
