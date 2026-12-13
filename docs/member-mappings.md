# Discord IDとWebメンバーIDの対応表

メンバーの逆引きは `aitc-discord-bot` が所有し、MasterTable（`aitc-discord-bot-master-dev` / `aitc-discord-bot-master-prod`）を直接参照します。`WebLookupApiId` / `WebLookupRegion` とWeb側の逆引きAPIは使用しません。`WebProfileBaseUrl` は投稿するプロフィールリンクのURLとして引き続き設定します。

対応表のキーは `PK = DISCORD#<discord-id>`、`SK = -`（ハイフン固定）です。登録・取得・削除はすべてこのキーを使用します。

## テーブルの作成・設定

1. `stateful.template.yaml` の変更セットを作成・適用し、MasterTableを作成します。
2. `template.yaml` のアプリ変更セットを作成・適用します。デプロイスクリプトがstateful出力 `MasterTableName` / `MasterTableArn` を取得します。
3. 次のCSVから対応表を登録します。作成直後のMasterTableには実データはありません。

ワーカーはMasterTableを読むだけです。登録用のAWSプロファイルには、statefulスタックのDescribeStacksと、対象MasterTableのPutItem／DeleteItem権限が必要です。MasterTableは暗号化・PITR・Retainを有効にし、TTLは設けません。

## CSVの準備

```powershell
Copy-Item .\config\member-mappings.example.csv .\config\member-mappings.csv
```

CSVはUTF-8（BOM付きも可）とし、Webで使用している既存のIDへ例示値を置き換えます。

```csv
memberId,ignore,discordId,discordId2
alice,false,555555555555555555,555555555555555556
bob,false,555555555555555557,
carol,true,555555555555555558,555555555555555559
```

列名は `memberId`、`ignore`、`discordId`、`discordId2` です。`memberId` は新しく採番せず、`aitc-web-infra` のメンバーIDをそのまま使用します。上の例ではaliceの対応を2件、bobの対応を1件登録し、carolの行は無視します。Web側の変更やインポートは不要です。

既存形式の `id` を `memberId` の代わりに使うCSVも引き続き利用できます。`ignore` / `discordId2` 列の省略にも対応し、それ以外の列は読み飛ばします。

- Discord IDは文字列として扱います。表計算ソフトで桁落ち・指数表記へ変換しないでください。
- `ignore` が `true` の行は、両方のDiscord IDを含めて検証・登録の対象外です。前後の空白と大文字・小文字の違いは無視します。`false` または空欄の行は取込対象です。
- `discordId` と `discordId2` のそれぞれについて、値があれば同じ `memberId` の対応を別アイテムとして登録します。`discordId` が空でも `discordId2` があれば登録し、両方が空の行は登録対象外です。
- 取込対象の両列・全行を通じて重複したDiscord ID、不正なID、対応が1件もないCSVは適用前に拒否します。
- 実値を入れた `config/*.csv` はGitの対象外です。`.example.csv` だけを管理します。

## 登録・更新

リポジトリルートのPowerShell 7.4以降で実行します。devの例です。

管理用Pythonスクリプトはuvで実行します。先頭の `# /// script` コメントにPythonの要件と `boto3[crt]` / `botocore` の依存バージョンを宣言しており、uvが専用の実行環境を用意します（[uvのインライン依存宣言](https://docs.astral.sh/uv/guides/scripts/#declaring-script-dependencies)）。PowerShellスクリプトもこの宣言を利用して呼び出します。`aws login` の認証に必要なAWS CRT（`awscrt`）もこの宣言から導入します（[Boto3の認証要件](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html#login-with-console-credentials)）。

```powershell
$configPath = '.\config\dev.json'
.\scripts\manage-member-mappings.ps1 -ConfigPath $configPath -CsvPath .\config\member-mappings.csv
```

既定ではCSVの検証と対象テーブル・件数の表示だけを行います。適用には `-Apply` を付けます。

```powershell
.\scripts\manage-member-mappings.ps1 -ConfigPath $configPath -CsvPath .\config\member-mappings.csv -Apply
```

Pythonスクリプトを直接実行する場合は、テーブル名・AWSプロファイル・リージョンを明示します。次のコマンドは検証のみで、登録・更新する場合は末尾に `--apply` を追加します。

```powershell
uv run .\scripts\manage-member-mappings.py `
    --csv .\config\member-mappings.csv `
    --table-name aitc-discord-bot-master-dev `
    --profile aitc-dev `
    --region ap-northeast-1
```

`--profile` は手元で設定したAWSプロファイル名に置き換えてください。

`Mapping operation failed: MissingDependencyException` が出た場合は、CRTなしの環境で `aws login` 認証を利用している可能性があります。最新のスクリプトをuv経由で再実行し、先頭の `boto3[crt]` 宣言を反映してください。初回は不足パッケージを取得するためネットワーク接続が必要です。

Discord IDごとのupsertです。同じDiscord IDが既にあればメンバーIDを上書きします。CSVにない既存行や、`ignore=true`・両方のDiscord IDが空の行に対応する既存データは削除しません。Discord IDを変更した場合、古いIDの対応は次の削除操作で明示的に削除します。

CSV全体を事前検証してから、1件ずつ保存します。CSV全体を1トランザクションで確定する方式ではありません。途中のAWSエラーで停止した場合は、原因を解消して同じCSVを再適用できます。

## 削除

削除対象を検証・表示し、続けて適用します。

```powershell
.\scripts\manage-member-mappings.ps1 -ConfigPath $configPath -DeleteDiscordId '555555555555555555'
.\scripts\manage-member-mappings.ps1 -ConfigPath $configPath -DeleteDiscordId '555555555555555555' -Apply
```

削除済みのIDへ同じ操作を再実行できます。

## 配信時の扱い

`MemberMappingRepository.resolve` がMasterTableを強い整合性で参照します。対応が存在すれば `WebProfileBaseUrl` にWebメンバーIDを付けたプロフィールリンクを表示し、未登録ならボタンを省略して作品を投稿します。変更は次の読み取りから反映されます。

DynamoDBの権限エラー・障害や不正な保存データは、未登録として扱わず配信を再試行します。実際にWebメンバーが存在するかの照合は登録者が行ってください。
