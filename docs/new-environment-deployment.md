# 新規環境へのデプロイ手順

空の環境から `/ping`・`/zako`・`/gatcha` を使える状態にする手順です。作業端末はWindows、実行シェルはPowerShell 7.4以降を前提とします。ビルド前に [zakoの画像準備](zako.md#画像の準備) に従い、`image/zako/typeA/` の画像と `image/zako/typeB/thumbnail.png` を配置してください。画像不足時はビルドを停止します。

以下の順序で作業します。

1. DiscordアプリとWebメンバーID・Discord IDの対応CSVを準備する。
2. 環境別設定、成果物用S3バケット、Bot Tokenを準備する。
3. statefulスタックを作成・適用する。
4. アプリスタックを作成・適用する。
5. DiscordのEndpoint URLとコマンドを登録する。
6. MasterTableの対応表、登録元チャンネル・作品・自動投稿設定を登録し、動作確認する。

本書は新規作成用です。既存スタックからDynamoDB・SQSを引き継ぐ場合は、[READMEのリソース移管手順](../README.md#既存スタックからstatefulリソースを移管する場合) を先に確認してください。

## 1. 作業端末とAWSアクセスを準備する

必要なツールはGit、PowerShell 7.4以降、AWS CLI v2、uvです。Python 3.13はuvで用意できます。Node.js、Docker、SAM CLIは使用しません。

```powershell
$PSVersionTable.PSVersion
git --version
aws --version
uv --version
uv python install 3.13
```

リポジトリを取得し、デプロイ対象のコードをチェックアウトします。現在の実装ブランチを取得する例です。取得済みの場合は、そのリポジトリのルートへ移動します。以降の相対パスもすべてリポジトリルートを基準にします。

```powershell
git clone https://github.com/A-ITC/aitc-discord-bot.git
Set-Location .\aitc-discord-bot
git switch codex/issue-3-gatcha
git rev-parse HEAD
```

AWSプロファイルを準備します。以下はIAM Identity Centerを使う場合の例です。既存の有効なプロファイルがある場合は、その名前を使用します。

```powershell
$awsProfile = 'aitc-dev'
$awsRegion = 'ap-northeast-1'
aws configure sso --profile $awsProfile
aws sso login --profile $awsProfile
aws sts get-caller-identity --profile $awsProfile --region $awsRegion --no-cli-pager
aws configure set cli_history disabled --profile $awsProfile
```

表示されたAWSアカウントを確認します。デプロイはCloudFormationのサービスロールを指定せず、作業者の認証情報で実行します。その認証主体には次の操作権限が必要です。

| 用途 | 必要な操作の範囲 |
| --- | --- |
| スタック作成・適用 | CloudFormationの検証、変更セット作成・参照・実行、スタック参照・待機 |
| リソース作成 | Lambda、API Gateway v2、IAM、CloudWatch Logs、DynamoDB、SQS、EventBridge Scheduler |
| ロールの割り当て | IAMロール・ポリシーの作成と、Lambda／Scheduler等への `iam:PassRole` |
| 成果物 | S3バケット作成、リージョン参照、ZIPのPutObject |
| メンバー対応表の管理 | MasterTableへのPutItem／DeleteItemと、statefulスタックのDescribeStacks |
| Tokenの保存・利用 | 指定SSMパラメーターのPutParameter／GetParameter、SecureStringで使用するKMSキーの利用 |

実行時のLambda用IAMロールはテンプレートから作成されます。アプリ側の変更セット作成ではスクリプトが `CAPABILITY_IAM` を指定します。

## 2. Discordアプリと関連サービスを準備する

### Discordアプリ

1. [Discord Developer Portal](https://discord.com/developers/applications) でアプリを作成します。
2. **General Information** のApplication IDとPublic Keyを控えます。
3. **Bot** でBot Tokenを発行します。Tokenは後の非表示入力に使用します。
4. **Privileged Gateway Intents** の **MESSAGE CONTENT INTENT** を有効にします。審査対象のアプリでは必要な承認も取得します。本文・添付の取得にはHTTP API側でもこの設定が影響します。[Discord公式仕様](https://docs.discord.com/developers/events/gateway#message-content-intent)
5. **Installation** のGuild Installに `bot` と `applications.commands` のスコープを設定し、登録元とすべての投稿先サーバーへインストールします。[インストールの公式手順](https://docs.discord.com/developers/quick-start/getting-started#installing-your-app)

Botの権限は、チャンネルごとの上書きも含めて設定します。

| 場所 | 必要な権限 |
| --- | --- |
| 登録元チャンネル | チャンネルを見る、メッセージ履歴を読む |
| 投稿先チャンネル | チャンネルを見る、メッセージを送信、ファイルを添付、埋め込みリンク |

Discordで開発者モードを有効にし、登録元・投稿先のサーバーIDとチャンネルIDを取得します。登録元と投稿先は通常のテキストチャンネルまたはアナウンスチャンネルを使用します。スレッドは対象外です。

devとprodには別のDiscordアプリ・Bot Tokenを用意します。アプリごとにInteractions Endpoint URLを設定するため、各環境のアプリとEndpoint URLを対応させます。

### 管理操作用ロール

現状の管理者ロールIDは、[domain.py](../lambda/discord_bot/gatcha/domain.py) の `ADMIN_ROLE_ID = "840827308251283456"` に固定されています。チャンネル・作品・タイマーを管理する実行者に、このロールを付与します。

新しいDiscordサーバーを登録元にする場合は、そのサーバーで作成した管理用ロールのIDへ `ADMIN_ROLE_ID` を変更してからテスト・ビルドしてください。このIDを設定ファイルから切り替える機能は現在ありません。

### WebメンバーIDの対応表

`aitc-web-infra` で使用している既存メンバーIDとDiscord IDの対応をCSVで用意します。Bot自身のMasterTableに登録し、受付・ワーカーが直接GetItemで逆引きします。[対応表の管理手順](member-mappings.md) を参照してください。

Web側の逆引きAPI、API GatewayのID・リージョン、API呼び出し権限の準備は不要です。`WebLookupApiId` / `WebLookupRegion` は設定しません。`WebProfileBaseUrl` には既存WebサイトのHTTPS Originを設定し、プロフィールリンクの生成に使用します。

MasterTableが空でも作品は配信できますが、対応が未登録の投稿者のプロフィールボタンは省略します。DynamoDBの障害や不正な対応データは配信の再試行になります。登録するメンバーIDがWeb側に存在することは登録者が確認してください。

## 3. 環境別設定ファイルを作成する

dev環境の例です。

```powershell
$configPath = '.\config\dev.json'
Copy-Item -LiteralPath .\config\prod.example.json -Destination $configPath
```

コピーしたファイルをエディターで編集します。以下のID・公開鍵・バケット名・API IDは例示値なので、準備した環境の値に置き換えてください。

```json
{
  "AwsProfile": "aitc-dev",
  "AwsRegion": "ap-northeast-1",
  "Environment": "dev",
  "StackName": "aitc-discord-bot-dev",
  "StatefulStackName": "aitc-discord-bot-dev-stateful",
  "ArtifactBucket": "aitc-discord-bot-artifacts-123456789012-ap-northeast-1",
  "DiscordApplicationId": "111111111111111111",
  "DiscordPublicKey": "REPLACE_WITH_64_HEXADECIMAL_CHARACTERS",
  "AllowedGuildIds": ["222222222222222222", "222222222222222223"],
  "BotTokenParameterName": "/aitc-discord-bot/dev/bot-token",
  "AITCGuildId": "222222222222222222",
  "AnnouncementChannelId": "",
  "WebProfileBaseUrl": "https://a-i-t-c.com"
}
```

| 設定 | 指定内容 |
| --- | --- |
| `AwsProfile` / `AwsRegion` | 使用するAWSプロファイルとBotを配置するリージョン |
| `Environment` | `dev` または `prod`。省略すると `prod` |
| `StackName` | API・Lambda・IAM・Scheduler等を管理するアプリスタック名 |
| `StatefulStackName` | DynamoDB・SQSを管理する別のスタック名。省略すると `<StackName>-stateful` |
| `ArtifactBucket` | Botと同じリージョンに作成する成果物用S3バケット名 |
| `DiscordApplicationId` | DiscordのApplication ID。文字列 |
| `DiscordPublicKey` | 同じアプリのPublic Key。64桁の16進数文字列 |
| `AllowedGuildIds` | コマンド利用を許可するサーバーIDの配列。各IDは文字列 |
| `AITCGuildId` | AITCサーバーID。`AllowedGuildIds` に含める |
| `AnnouncementChannelId` | AITCサーバー内の定時投稿先。空文字列または省略で定時投稿を無効化 |
| `BotTokenParameterName` | Bot Tokenを保存するSSMパラメーター名 |
| `WebProfileBaseUrl` | プロフィール表示用WebサイトのHTTPS Origin。パスやクエリを含めない |

prodは `config/prod.json` を作り、`Environment`・スタック名・Tokenの保存先・Discordアプリ等をprod用に設定します。以降のコマンドでは、常に同じ `$configPath` を指定してください。各スクリプトはこの指定を省略すると `config/prod.json` を使用します。実値を入れた `config/*.json` はGitの対象外です。

現在の実装では、DynamoDB名は `aitc-discord-bot-object-${Environment}` と `aitc-discord-bot-master-${Environment}` に固定されます。同じAWSアカウント・リージョンで、同じEnvironmentのテーブルを複数スタックから新規作成しないでください。両スタックは同一アカウント・リージョンに配置します。

## 4. 成果物用S3バケットとBot Tokenを準備する

設定を読み込み、使用先を確認します。

```powershell
$config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
aws sts get-caller-identity --profile $config.AwsProfile --region $config.AwsRegion --no-cli-pager
```

`ArtifactBucket` はテンプレートから作成されないため、未作成なら先に作成します。以下は汎用S3バケットの新規作成例です。使用済みのバケット名では実行しません。

```powershell
$bucketArguments = @(
    's3api', 'create-bucket',
    '--bucket', $config.ArtifactBucket,
    '--profile', $config.AwsProfile,
    '--region', $config.AwsRegion,
    '--no-cli-pager'
)
if ($config.AwsRegion -ne 'us-east-1') {
    $bucketArguments += @('--create-bucket-configuration', "LocationConstraint=$($config.AwsRegion)")
}
aws @bucketArguments
if ($LASTEXITCODE -ne 0) { throw 'S3 bucket creation failed' }
```

バケットは非公開にし、パブリックアクセスをブロックします。名前は汎用バケットの名前空間で一意なものを選びます。リージョン指定の詳細は [AWS CLIのcreate-bucket仕様](https://docs.aws.amazon.com/cli/latest/reference/s3api/create-bucket.html) を参照してください。既存バケットを利用する場合も、Botと同じリージョンであることを確認します。

次にBot Tokenを保存します。

```powershell
aws configure set cli_history disabled --profile $config.AwsProfile
.\scripts\save-bot-token.ps1 -ConfigPath $configPath
```

プロンプトへ同じDiscordアプリのBot Tokenを入力します。SecureStringとして保存し、既存の同名パラメーターがあれば上書きします。Tokenを設定JSONやコマンド引数へ直接書かないでください。スクリプトはWindowsの一時ディレクトリのACLを確認して使用し、終了時に削除します。ACL確認に失敗した場合は通常のWindows PowerShell 7セッションから実行します。

## 5. ローカルテストを実行する

```powershell
.\scripts\test.ps1
```

Pythonテスト、両テンプレートのcfn-lint、コマンド管理・ビルド・デプロイ・Token保存スクリプトのモックテストを実行します。実環境へ投稿したり、AWSリソースを作成したりするテストではありません。

依存は `requirements.txt` / `requirements-dev.txt` の固定版をuvが取得します。作業端末からPyPI、AWS API、Discord APIへ接続できることを確認してください。

## 6. statefulスタックを作成・適用する

まずObjectTable・MasterTable・通常SQSキュー・DLQを作成します。

```powershell
.\scripts\deploy-stateful.ps1 -ConfigPath $configPath
```

この実行ではテンプレート検証とCREATE変更セットの作成を行います。Lambdaのビルド・ZIPのアップロードは行いません。表示されたAWSアカウント・リージョン・スタック名、追加される4リソースとEnvironmentを確認します。

出力の `Prepared manual-...` と、適用コマンドを控えます。以下の値を**表示された変更セット名**に置き換えて適用します。

```powershell
$statefulChangeSet = '<stateful側で表示されたmanual-...>'
.\scripts\deploy-stateful.ps1 -ConfigPath $configPath -ExecuteChangeSet $statefulChangeSet
```

スクリプトがCREATE完了を待ち、次の出力を表示します。

| 出力 | 内容 |
| --- | --- |
| `MasterTableName` / `MasterTableArn` | メンバー対応表用のDynamoDBテーブル |
| `GatchaTableName` / `GatchaTableArn` | 作品・設定・履歴用のDynamoDBテーブル |
| `GatchaQueueUrl` / `GatchaQueueArn` | 通常キュー |
| `GatchaDeadLetterQueueUrl` | DLQ |

初回の変更セット作成後はスタックが `REVIEW_IN_PROGRESS` になります。その変更セットの適用が終わるまで、同じものを使用します。

## 7. アプリスタックを作成・適用する

statefulスタックの適用完了後に実行します。

既存のstatefulスタックにMasterTableを追加する場合も、先に手順6のstateful側をUPDATEとして作成・適用します。アプリのデプロイはMasterTableの出力も必須とするため、旧statefulスタックのままでは停止します。

```powershell
.\scripts\deploy.ps1 -ConfigPath $configPath
```

この実行は次の処理を行います。

1. statefulスタックの完了状態と必要な出力を確認する。
2. 標準テストを実行する。
3. Linux arm64・Python 3.13向けの依存を含むZIPをビルドする。
4. `dist/lambda-<SHA256>.zip` をS3へアップロードする。
5. API・3つのLambda・IAM・ログ・Scheduler・SQSトリガー等のCREATE変更セットを作成する。

現在のS3キーはEnvironmentにかかわらず `aitc-discord-bot/prod/lambda-<SHA256>.zip` です。環境別のバケット名を指定すると成果物も分離できます。

変更内容を確認し、アプリ側で表示された変更セット名を指定して適用します。stateful側の変更セット名とは別です。

```powershell
$applicationChangeSet = '<アプリ側で表示されたmanual-...>'
.\scripts\deploy.ps1 -ConfigPath $configPath -ExecuteChangeSet $applicationChangeSet
```

適用ではレビュー済みの変更セットを使用し、再ビルドは行いません。完了後に `InteractionsEndpointUrl` などのOutputsを表示します。通常のデプロイではDiscordのEndpoint URLやコマンド登録は変更しません。

必要に応じて、実際にビルドされたZIPも確認できます。

```powershell
$applicationRunDirectory = '<アプリ側で表示されたdist/deploy-...のパス>'
$deploymentParameters = Get-Content -LiteralPath (Join-Path $applicationRunDirectory 'parameters.json') -Raw | ConvertFrom-Json
$artifactKey = ($deploymentParameters | Where-Object ParameterKey -EQ 'ArtifactKey').ParameterValue
$artifactPath = Join-Path .\dist ([IO.Path]::GetFileName($artifactKey))
uv run --no-project --python 3.13 python .\tests\scripts\check_artifact.py $artifactPath
```

## 8. DiscordのEndpoint URLを設定する

1. 同じDiscordアプリのDeveloper Portalを開きます。
2. **General Information** の **Interactions Endpoint URL** に、アプリスタックの `InteractionsEndpointUrl` をそのまま設定します。値には `/interactions` が含まれています。
3. 保存時の署名付きPINGによる検証に成功することを確認します。[Discordの設定手順](https://docs.discord.com/developers/quick-start/getting-started#adding-an-interaction-endpoint-url)

この構成はHTTP InteractionとREST APIを使用します。常駐Botプロセスの起動は不要です。Botのオンライン表示だけで稼働を判断せず、次のコマンド実行で確認します。

## 9. Discordコマンドを登録する

まず対象サーバーを確認し、続けて登録します。

```powershell
.\scripts\sync-commands.ps1 -ConfigPath $configPath -WhatIf
.\scripts\sync-commands.ps1 -ConfigPath $configPath
```

`-WhatIf` は登録対象の表示だけを行います。実行時にはSSMのTokenとApplication IDの一致を確認し、ギルドコマンドを同名upsertしてGETで照合します。

| 登録先 | 登録するコマンド |
| --- | --- |
| AITCサーバー | `/ping`、`/zako`、全サブコマンドを含む `/gatcha`、メッセージメニューの `gatcha register` / `gatcha remove`、`/scheduled_post` |
| その他の許可サーバー | `/ping`、`/zako`、`draw` のみを含む `/gatcha` |

新規環境では `migrate-commands.ps1` のApply／Restoreは使用しません。既存Botの廃止・復元用の手順はREADMEで別途扱います。

## 10. チャンネル・作品・自動投稿設定を登録する

作成直後のDynamoDBには登録元チャンネル・作品・タイマー設定がありません。Discordの管理コマンドから登録します。

プロフィールリンクを表示する場合は、先に対応表をMasterTableへ登録します。

```powershell
Copy-Item .\config\member-mappings.example.csv .\config\member-mappings.csv
# CSVを編集し、既存のWebメンバーIDとDiscord IDを記入する
.\scripts\manage-member-mappings.ps1 -ConfigPath $configPath -CsvPath .\config\member-mappings.csv
.\scripts\manage-member-mappings.ps1 -ConfigPath $configPath -CsvPath .\config\member-mappings.csv -Apply
```

最初の実行は入力の検証だけ、`-Apply` 付きが登録・更新です。[CSV形式と削除手順](member-mappings.md) を参照してください。

1. 登録元サーバーで管理用ロールを持つ利用者が、作品を置くチャンネルで `/gatcha channel add` を実行します。
2. 同じチャンネルに本文や添付のある作品を投稿し、対象メッセージのアプリメニューから **gatcha register** を実行します。登録した作品が抽選対象になります。
3. 許可サーバーの投稿先チャンネルで `/gatcha draw` を実行します。登録元の選択肢は現在 **AITC** のみで、実際の参照先は `AITCGuildId` です。
4. 自動投稿を使う場合は、登録元サーバーで `/gatcha timer config` を実行します。`guild` に投稿先サーバーID、`channel` に投稿先チャンネルIDを文字列で入力し、`day` と `hour` は選択リストから指定します。時刻はJST、1サーバーにつき1チャンネル・週1枠です。

例：`guild` に投稿先サーバーID、`channel` に投稿先チャンネルID、`day` に月曜、`hour` に09:00を選ぶと、毎週月曜09:00の枠で自動投稿します。Schedulerは毎正時に設定を読みます。タイマー登録前は自動投稿しません。

動作確認後に自動投稿を止める場合は、登録元サーバーから `/gatcha timer remove` で対象の `guild` を指定します。

## 11. 動作を確認する

| 確認 | 期待する結果 |
| --- | --- |
| 各許可サーバーで `/ping` | 実行者だけに `Pong!` が表示される |
| 管理用ロールを持たない利用者の管理操作 | 管理操作が拒否される |
| 登録作品の手動抽選 | 作品が公開投稿され、画像・音声等が再添付される |
| Webメンバー対応が登録済みの投稿者 | プロフィールボタンが表示され、ログイン後に閲覧できる |
| 対応未登録の投稿者 | ボタンを省略して投稿される |
| 設定したJSTの曜日・時刻 | 自動投稿される |
| 同じ投稿先での手動連続抽選 | クールダウンなしで連続抽選できる。同時実行は配信ロックで順に処理する |
| コマンド履歴 | `SLASH_COMMANDS_HISTORY` にpingやgatchaの受付・結果が記録される |
| 投稿履歴 | `GATCHA_HISTORY` に投稿結果が記録され、成功時は `SUCCESS` になる |

`GATCHA_HISTORY` には `action`・`skipped` を保存しません。手動抽選はコマンド履歴と投稿履歴の両方、自動投稿は投稿履歴のみに記録されます。キーや保存属性は [DynamoDBデータ設計](data-tables.md) を参照してください。

ワーカーのログを確認する例です。

```powershell
aws logs tail "/aws/lambda/$($config.StackName)-command-worker" --since 10m --follow --profile $config.AwsProfile --region $config.AwsRegion
```

受付Lambdaは `/aws/lambda/<StackName>-command-intake`、定時起動Lambdaは `/aws/lambda/<StackName>-gatcha-scheduler` にログを出力します。初回起動を含め、Discordの初回応答期限内に応答することを実環境で確認します。

全コマンドはAWS SDK初期化前にCallback APIへ仮応答を送り、その後に履歴保存・受付内の共通実行処理・最終返信を行います。3つのLambdaがLoggingConfigのJSON・INFO設定になっていること、受付の `Interaction request completed`・`Result notification completed` の完了ログ、保存履歴とDiscordの実応答を確認してください。細かな段階ログやログへのジョブID付与は行いません。[CloudWatch検索例と障害調査手順](diagnostics.md)に、説明・例外本文・トレースバックを使う調査と、UNKNOWN・通知期限切れ・定時投入の途中失敗・DLQの確認方法をまとめています。仮応答後のAWS処理のため受付Lambdaは25秒、API Gatewayの統合は30秒のタイムアウトです。Discordの初回応答期限は3秒のままです。

## 12. 導入時に止まった場合

| 症状 | 確認する箇所 |
| --- | --- |
| アプリデプロイがstateful確認で停止する | statefulスタックが適用済みか、設定のアカウント・リージョン・スタック名、MasterTableを含む7つのOutputs |
| テーブル名の重複で作成できない | 同じEnvironmentのテーブルやRetainされたテーブルが既に存在していないか |
| `describe-change-set` が `exit 254` で停止する | AWSエラー種別、変更セット名、作成時と同じアカウント・リージョン・スタックか、`cloudformation:DescribeChangeSet` 権限 |
| 変更セットのパラメーター不一致 | 作成時と適用時に同じ設定ファイルを使っているか。変更した場合は変更セットを見直す |
| Endpoint URLの検証に失敗する | `/interactions` を含むURL、Application IDとPublic Key、受付Lambdaのログ |
| コマンド同期が失敗する | TokenとApplication IDの組み合わせ、Botの各サーバーへの導入、AWS CLI履歴設定、SSM／KMS権限 |
| 管理コマンドが拒否される | 実行サーバーが登録元か、実行者のロールIDが `ADMIN_ROLE_ID` と一致するか |
| データは登録されたがDiscordが応答しない | 受付Lambdaが先行Callback対応版に更新済みか、Callbackやワーカー返信の例外ログ・トレースバック |
| 「処理中」のまま結果が出ない | 受付の完了ログ・例外ログ、Lambdaのタイムアウト、コマンド履歴、SQS・ワーカーログ。受付内処理中の強制終了では仮応答だけが残る場合あり |
| 配信可能な作品がない | 有効な登録元チャンネルと登録作品、チャンネル権限、MESSAGE CONTENT INTENT、本文・添付・容量 |
| 抽選受付後に投稿されない | ワーカーログ、SQS・DLQ、SSM Token、MasterTableのGetItem権限・対応データ、Botの投稿権限 |
| 履歴が `UNKNOWN` | 実際のDiscord投稿と照合する。重複投稿を防ぐため機械的に再実行可能状態へ戻さない |

`describe-change-set` の `exit 254` は、変更セットの参照要求にAWSがエラーを返したことを示します。この参照に失敗した実行では、変更セットの適用には進んでいません。スクリプトはAWSエラーコードを表示しますが、応答本文は表示しません。詳細は、同じ設定と変更セット名で以下の参照コマンドを直接実行して確認します。

```powershell
$config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
aws cloudformation describe-change-set --stack-name $config.StatefulStackName --change-set-name $statefulChangeSet --profile $config.AwsProfile --region $config.AwsRegion --no-cli-pager
aws cloudformation list-change-sets --stack-name $config.StatefulStackName --profile $config.AwsProfile --region $config.AwsRegion --query 'Summaries[].{Name:ChangeSetName,Status:Status,ExecutionStatus:ExecutionStatus}' --output table --no-cli-pager
```

設定の `StatefulStackName` を省略している場合は、`--stack-name` に `"$($config.StackName)-stateful"` を指定します。`ChangeSetNotFound` なら名前と参照先を、`ValidationError` ならAWSの詳細メッセージを、`AccessDenied` なら実行者の権限を確認します。変更セット名はstateful側の作成結果を使い、アプリ側の名前や手順書のプレースホルダーと取り違えないでください。見つからない場合はアカウント・リージョン・スタックを確認してから、作成・レビューの手順へ戻ります。

CloudFormation適用失敗時はスタックイベントを確認します。初回作成に失敗して `ROLLBACK_COMPLETE` になった場合は、その状態に対する復旧方針を決めてから再作成します。DynamoDBと両SQSキュー、ログはRetain対象なので、スタックの削除だけで全リソースが消える構成ではありません。

通常のコード更新では、同じ設定ファイルで `deploy.ps1` の変更セット作成・適用を行います。statefulテンプレートを変更した場合はstateful側も更新します。コマンド定義を変更した場合は、デプロイ後に `sync-commands.ps1` を実行します。
