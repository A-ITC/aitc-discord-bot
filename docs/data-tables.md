# DynamoDBデータ設計

mailは同じObjectTableに `MAIL_CONFIG` / `MAIL_HISTORY` を追加します。キー・属性・本文を保存しない方針・処理状態は [mailの保存仕様](mail.md#保存と障害時の扱い) を参照してください。

## テーブルと共通ルール

CloudFormationの論理IDは `ObjectTable`、DynamoDBのテーブル名は `aitc-discord-bot-object-${Environment}` です。`stateful.template.yaml` の `Environment` パラメーターは `dev` / `prod` を受け取り、既定値は `prod` です。通常キュー・DLQと同じ独立スタックで管理します。アプリの `template.yaml` はstatefulスタック出力 `GatchaTableName` / `GatchaTableArn` をパラメーターで受け取り、Lambda環境変数 `GATCHA_TABLE_NAME` とIAM権限に使用します。アプリ側の同名出力 `GatchaTableName` もこの値を返します。

メンバー対応表は別の `MasterTable`（`aitc-discord-bot-master-${Environment}`）に保存します。こちらも同じstatefulスタックで管理し、暗号化・PITR・Retain、PK/SKのキー構成、TTLなしという共通設定を使用します。stateful出力 `MasterTableName` / `MasterTableArn` をアプリへ渡し、配信ワーカーだけに `MASTER_TABLE_NAME` とGetItem権限を設定します。

| 項目 | 定義 |
| --- | --- |
| パーティションキー（HK） | `PK`：文字列（`S`） |
| ソートキー | `SK`：文字列（`S`） |
| 課金 | オンデマンド（`PAY_PER_REQUEST`） |
| 暗号化・復旧 | サーバーサイド暗号化、PITR有効 |
| インデックス | GSI・LSIなし |
| TTL | 未設定。履歴は全状態を期限なしで保持 |
| スタック削除・テーブル置換 | `DeletionPolicy`、`UpdateReplacePolicy` ともに `Retain` |

複数種類のアイテムを1つのテーブルに格納し、キーの接頭辞で識別します。登録元と作品は登録元ギルドごと、投稿履歴は投稿先ギルド・登録元ギルド・手動／自動ごとに分けます。作品の投稿履歴は `GATCHA_HISTORY`、全コマンドの受付・実行履歴は `SLASH_COMMANDS_HISTORY` に保存します。登録元の選択リストは現在 `AITC`（値 `aitc`）のみで、その実IDは `AITCGuildId` から解決します。

DiscordのIDは文字列です。`timestamp` と `posted_timestamp_ms` はUNIX時刻のミリ秒、`leaseUntil` と `until` は秒です。以下のJSON例はDynamoDBの型付き形式ではなく、通常のJSONで表します。

既存データはない前提の変更です。旧形式のキー・独立したジョブ状態・旧SQSジョブを読み替える互換処理や、データ移行処理は設けません。

## ObjectTableのキー構成

| データ | `PK` | `SK` | 管理単位 |
| --- | --- | --- | --- |
| 登録元チャンネル | `SOURCES\|<source-guild-id>` | `<channel-id>` | 登録元ギルド・チャンネル |
| 登録作品 | `WORKS\|<source-guild-id>` | `<channel-id>\|<message-id>` | 作品1件。手動・自動共用 |
| 自動投稿設定 | `TIMERS` | `GUILD#<destination-guild-id>` | 投稿先ギルドごとに1設定 |
| 投稿履歴・実行状態 | `GATCHA_HISTORY\|<destination-guild-id>\|<source-guild-id>\|<mode>` | `<timestampの16桁ゼロ埋め>\|<job-id>` | 投稿先・登録元・手動／自動 |
| 月替わり・周年投稿履歴 | `ANNOUNCEMENT_HISTORY\|<guild-id>\|<category>` | `<timestampの16桁ゼロ埋め>\|<job-id>` | AITCサーバー・月替わり（monthly）／周年（anniversary） |
| コマンド履歴・実行状態 | `SLASH_COMMANDS_HISTORY\|<execution-guild-id>` | `<timestampの16桁ゼロ埋め>\|<job-id>` | コマンドを実行したギルド |
| 配信ロック | `LOCK\|<destination-guild-id>\|<source-guild-id>\|<mode>` | `STATE` | 投稿履歴と同じ単位 |

`mode` は `MANUAL` または `AUTO` です。表内の `\|` はMarkdown用のエスケープで、保存値には通常の `|` を使います。独立した `JOB#<job-id>` アイテムは作成しません。

## MasterTableのメンバー対応表

Discord IDから、`aitc-web-infra` の既存WebメンバーIDを取得するためのBot所有データです。Web APIへの問い合わせやWeb側のDynamoDBへのアクセスは行いません。

キーには次の値を保存します。

- `PK`: `DISCORD#<discord-id>`。`discord-id` は対応を登録するDiscordユーザーのIDで、配信時には元作品の投稿者IDで検索します。ギルドIDやWebメンバーIDではありません。
- `SK`: `-`（ハイフン）の固定値です。Discordユーザー1人につき対応表を1件保持します。

| 属性 | 型 | 内容 |
| --- | --- | --- |
| `PK` | string | `DISCORD#<discord-id>` |
| `SK` | string | 固定値 `-`（ハイフン） |
| `discordId` | string | DiscordユーザーID。17〜20桁の数字文字列 |
| `memberId` | string | Web側で使用する既存メンバーID |

```json
{
  "PK": "DISCORD#555555555555555555",
  "SK": "-",
  "discordId": "555555555555555555",
  "memberId": "alice"
}
```

`MemberMappingRepository` が強い整合性のGetItemで読み、`resolve(discord_id)` がメンバーIDまたは未登録の `None` を返します。未登録ならプロフィールボタンを省略します。DynamoDBの障害や不正な保存データは例外にし、配信前の再試行へ進めます。`memberId` の存在確認はWeb側へ問い合わせないため、登録時に既存の正しいIDを指定してください。

`save(MemberMapping(...))` はDiscord IDをキーに登録・上書きし、`delete(discord_id)` はその対応を削除します。登録・削除は [対応表の管理手順](member-mappings.md) の管理スクリプトから行います。ワーカーに書き込み権限は付与しません。

## 登録元チャンネル

`/gatcha channel add/remove` が、実行したチャンネルを登録・無効化します。通常のテキスト／アナウンスチャンネルを対象とし、スレッドは登録できません。

キーには次の値を保存します。

- `PK`: `SOURCES|<source-guild-id>`。`source-guild-id` は作品の登録元となるDiscordサーバー（ギルド）のIDです。
- `SK`: `<channel-id>`。登録元ギルド内で登録・解除するチャンネルのDiscord IDそのものです。

```json
{
  "PK": "SOURCES|222222222222222222",
  "SK": "333333333333333333",
  "channel_id": "333333333333333333",
  "active": true,
  "revision": "00777777777777777777"
}
```

`active` は真偽値です。チャンネルを解除しても作品アイテムは保持し、再追加すると個別に無効化されていない登録作品が候補へ戻ります。

管理対象の `revision` は、操作したInteraction IDを20桁にゼロ埋めした文字列です。現在値が新しい値以下の場合だけアイテムを置き換え、遅れて届いた古い管理操作による上書きを防ぎます。

## 登録作品

メッセージのアプリメニュー `gatcha register/remove` で作品を明示的に登録・無効化します。チャンネルの未登録投稿を自動収集する処理はありません。配列へまとめず、作品1件を1アイテムにします。

キーには次の値を保存します。

- `PK`: `WORKS|<source-guild-id>`。`source-guild-id` は元作品が投稿されている登録元ギルドのDiscord IDです。
- `SK`: `<channel-id>|<message-id>`。元作品が投稿されているチャンネルのDiscord IDと、その作品のメッセージのDiscord IDを `|` で連結します。配信後のメッセージIDではありません。

```json
{
  "PK": "WORKS|222222222222222222",
  "SK": "333333333333333333|444444444444444444",
  "message_id": "444444444444444444",
  "channel_id": "333333333333333333",
  "active": true,
  "revision": "00777777777777777777"
}
```

登録時にはチャンネルの有効性と元投稿の本文・添付の存在を検証します。元投稿URLは保存せず、配信時に登録元ギルドID・チャンネルID・メッセージIDから次の形で構築します。

```text
https://discord.com/channels/<source-guild-id>/<channel-id>/<message-id>
```

抽選では、選択したギルドの有効な `SOURCES` を取得し、各チャンネルの `WORKS` をSKの `<channel-id>|` 接頭辞でQueryします。全有効チャンネルの有効作品を1つの候補集合にして、作品ごとに等確率で選びます。

個別解除は `active: false` にします。未登録作品の解除でも無効なアイテムと管理世代を残し、遅れて処理された古い登録による復活を防ぎます。配信時に `Unknown Message`（HTTP 404、Discordコード10008）を検知した場合も情報を残して無効化し、引き直します。この自動無効化は `revision` を変更しません。権限不足、空の投稿、容量超過はその回だけスキップします。

## 自動投稿設定

`/gatcha timer config guild:<ID> channel:<ID> day:月曜 hour:09:00 [server:aitc]` が、投稿先・登録元1ギルド・週1枠の投稿日時を置き換えます。`server` は選択リストで、省略時はAITCです。手動の `/gatcha draw [server:aitc]` も同じ選択肢を使い、自動投稿設定とは独立して登録元を指定します。

キーには次の値を保存します。

- `PK`: `TIMERS` の固定値です。すべてのギルドの自動投稿設定で共通です。
- `SK`: `GUILD#<destination-guild-id>`。`destination-guild-id` は `guild` 引数で指定する投稿先ギルドのDiscord IDです。コマンドを実行したギルドや登録元ギルドではなく、投稿先ギルドごとに1設定を識別します。

```json
{
  "PK": "TIMERS",
  "SK": "GUILD#222222222222222223",
  "guild_id": "222222222222222223",
  "channel_id": "333333333333333334",
  "source_guild_id": "222222222222222222",
  "slots": [{"day": 0, "hour": 9}],
  "active": true,
  "version": "777777777777777777",
  "revision": "00777777777777777777"
}
```

`guild_id` と `channel_id` は投稿先、`source_guild_id` は登録元です。`slots` は1要素の配列で、曜日はJSTの月曜=`0`〜日曜=`6`、時刻は毎正時の `0`〜`23` です。

`version` は設定操作のInteraction IDです。自動ジョブへ設定の世代と登録元を引き継ぎ、ワーカーは投稿先・登録元・世代・有効性を準備前と送信直前に照合します。`timer remove` は投稿先チャンネル・登録元・投稿枠を消し、`guild_id`、`active: false`、停止操作の `version` と `revision` を保持します。停止世代により古い設定ジョブからの復活を防ぎます。

## 投稿履歴

手動抽選と自動投稿の実行状態・投稿情報を `GATCHA_HISTORY|<destination-guild-id>|<source-guild-id>|<mode>` に保存します。処理権取得時や期限切れ判定時から記録し、成功のほか、処理中・再試行待ち・失敗・期限切れ・スキップ・送信結果不明も保持します。

キーには次の値を保存します。

- `PK`: `GATCHA_HISTORY|<destination-guild-id>|<source-guild-id>|<mode>`。`destination-guild-id` は投稿先ギルド、`source-guild-id` は元作品の登録元ギルドのDiscord IDです。`mode` は手動抽選なら `MANUAL`、自動投稿なら `AUTO` です。
- `SK`: `<timestampの16桁ゼロ埋め>|<job-id>`。`timestamp` はジョブの固定生成時刻（UNIX時刻のミリ秒）です。手動抽選の `job-id` はコマンドのInteraction ID、自動投稿では投稿先ギルドIDと予定時刻から生成した24文字のハッシュ値です。時刻とジョブIDの生成方法は後述の「生成時刻とジョブID」を参照してください。

| 属性 | 内容 |
| --- | --- |
| `job_id` | ジョブID |
| `timestamp` | キーと共通の固定生成時刻（epochミリ秒） |
| `guild_id` / `channel_id` | 投稿先ギルド・チャンネル |
| `source_guild_id` | 登録元ギルド |
| `mode` | `MANUAL` / `AUTO` |
| `status` | 下記の実行状態 |
| `leaseUntil` | 処理権取得時刻から80秒後。期限切れ判定のみの履歴にはない場合あり |
| `result` | 失敗・期限切れ・スキップ・送信結果不明の理由。必要時のみ |
| `source_channel_id` / `message_id` / `source_url` | 送信しようとした元投稿。送信前に保存 |
| `posted_message_id` | 送信成功応答で得たComponents V2の公開メッセージID |
| `details_payload_json` | 旧2通方式の追加表示JSON。履歴の読み取り互換用で、新規保存・追加送信には使わない |
| `details_message_id` | 旧2通方式の追加表示メッセージID。履歴の読み取り互換用 |
| `posted_timestamp_ms` / `posted_at` | 送信成功応答後に記録した時刻。epochミリ秒とUTC ISO文字列 |

属性更新は `SET` で行うため、再抽選で選び直した作品の情報などは更新され、明示的に置き換えていない属性は残ります。成功として数えるかどうかは `status` で判定します。

`action` と `skipped` は保存しません。手動・自動の区別には `mode` を使い、コマンドのactionは `SLASH_COMMANDS_HISTORY` に保存します。スキップした作品IDは1回のワーカー実行中だけメモリ上で保持し、再試行時には作品の状態を改めて確認します。

## 全コマンドの履歴

`ping`、`zako`、`gatcha draw`、チャンネル登録・解除、作品登録・解除、自動投稿設定・停止を `SLASH_COMMANDS_HISTORY|<execution-guild-id>` に保存します。既存のメッセージコンテキストメニューによる作品登録・解除も含めます。署名・アプリ・ギルド・コマンド識別情報を検証した後、受付を `QUEUED` として条件付きPutします。入力・ロールの検証で拒否した操作や未対応コマンドも `FAILED` を記録します。Discordの疎通確認用PING（Interaction type 1）は対象外です。

キーには次の値を保存します。

- `PK`: `SLASH_COMMANDS_HISTORY|<execution-guild-id>`。`execution-guild-id` はコマンドを実行したギルドのDiscord IDです。コマンド引数で別の投稿先ギルドを指定しても、実行したギルドの履歴に保存します。
- `SK`: `<timestampの16桁ゼロ埋め>|<job-id>`。`job-id` は受信したInteraction ID、`timestamp` はそのIDから復元したDiscord上の生成時刻（UNIX時刻のミリ秒）です。同じInteractionを再受信しても同じキーになります。

手動抽選ではコマンド履歴と投稿履歴の両方に同じジョブID・生成時刻を持ちます。投稿処理の状態は `GATCHA_HISTORY` を正として、処理終了時にコマンド履歴へ状態・結果を反映します。この反映だけが失敗した場合、再受信で投稿を繰り返さず反映を再実行します。自動投稿はコマンド受付を伴わないため `GATCHA_HISTORY` のみに記録します。抽選の重複回避にはコマンド履歴を使用しません。

| 属性 | 内容 |
| --- | --- |
| `job_id` | Interaction ID |
| `action` | `command` と `sub_command` を文字列で持つmap。例：`{"command":"gatcha","sub_command":"channel add"}` |
| `timestamp` | 固定生成時刻（epochミリ秒）。SKは16桁ゼロ埋めした時刻とジョブIDを `\|` で連結 |
| `guild_id` / `channel_id` | コマンドの実行場所 |
| `source_guild_id` | 検証を通過したgatchaの受付時に保存する登録元ギルド。pingや検証失敗時にはない |
| `status` / `leaseUntil` / `result` | 操作の実行状態・リース・結果。必要な属性のみ |
| `target_guild_id` / `target_channel_id` / `target_message_id` / `target_slots` | 操作の対象・投稿枠。該当する属性のみ |

```json
{
  "PK": "SLASH_COMMANDS_HISTORY|222222222222222222",
  "SK": "0001767225600000|777777777777777777",
  "job_id": "777777777777777777",
  "action": {"command": "gatcha", "sub_command": "channel add"},
  "timestamp": 1767225600000,
  "guild_id": "222222222222222222",
  "channel_id": "333333333333333333",
  "source_guild_id": "222222222222222222",
  "status": "SUCCESS",
  "leaseUntil": 1767225680
}
```

`ping` のactionは `{"command":"ping","sub_command":""}` です。サブコマンドがない場合も空文字列で保存します。SQSへ引き継ぐジョブのactionも同じmap形式です。コマンドパスだけを記録し、任意のオプション値やInteraction Tokenはコピーしません。

同じInteractionの再受付でキー・状態を初期化しません。完了済みや送信済みの状態を、遅れて届いた更新で処理中へ戻すことも防ぎます。同じ管理ジョブの再受信では成功済みの操作を再実行せず、管理対象の `revision` による古い操作の拒否も併用します。gatchaは先行Callbackの成功後に履歴を保存します。SQS投入前に失敗した場合は保存可能なら `FAILED`、SQS送信の結果が不明な場合は `RETRY` とし、既に受信したワーカーの実行を妨げません。Callbackが成功せず受付を中止した場合や、履歴を保存できなかった場合はアイテムが存在しないことがあります。

## 履歴共通の生成時刻と実行状態

### 生成時刻とジョブID

手動・管理操作の `job_id` はInteraction IDで、固定の `timestamp` はそのIDから復元したDiscordの生成時刻です。同じInteractionを受付し直しても同じ履歴キーになります。受付処理時刻はSQSの `created_at`、期限は受付時刻から840秒です。

自動ジョブのIDは `<投稿先guild-id>#<予定epoch秒>` のSHA-256先頭24文字です。`timestamp` は予定時刻のepochミリ秒とし、同じ定時イベントを処理し直しても同じキー・期限を使います。設定世代はSQSの `timer_version` で引き継ぎます。期限は予定時刻から300秒です。

`timestamp` とSKは投稿後も変更しません。履歴の「直近」はジョブ生成時刻順で、実際の投稿順とは前後する場合があります。同じミリ秒では `job_id` が並び順を決めます。

### 重複回避に使う履歴

投稿先ギルド・登録元ギルド・手動／自動が一致し、`status=SUCCESS` の履歴をSK降順で10件取得します。処理中や失敗などを飛ばして成功10件に達するか履歴が尽きるまでページングします。DynamoDBの `Limit` はフィルター前の評価件数なので、空の結果ページでも `LastEvaluatedKey` があれば継続します。

有効チャンネルの有効作品が10件以下なら全作品から抽選し、11件以上なら成功履歴の直近10件の作品を除外します。コマンド履歴は別PKで、投稿の候補除外に使いません。

### 状態と再試行

作品の公開は手動・自動とも `RUNNING → SENDING → DELIVERED → SUCCESS` で確定し、`result=completed` を保存します。手動はコマンドへの公開返信を編集し、結果リンクの追加通知は行いません。

| `status` | 意味・再受信時の扱い |
| --- | --- |
| `QUEUED` | コマンド受付済み。ワーカーはリース待ちなしで処理権を取得可能 |
| NOTIFYING | 操作結果を保存済みで通知待ち。通知だけを再試行し、成功後に completion_status へ遷移 |
| `RUNNING` | 処理権取得済み。リース中は待ち、期限後は再取得可能 |
| `RETRY` | 一時障害などで再試行待ち。再取得して再開 |
| `SENDING` | 送信し得る境界を保存済み。リース中は待ち、期限後は `UNKNOWN` |
| `DELIVERED` | 公開投稿のIDを保存済み。再送せず、成功確定または本人向け結果通知を再開する |
| `DETAILS_SENDING` | 旧2通方式の送信中状態。新規ジョブでは使用せず、既存履歴はリース切れで `UNKNOWN` とする |
| `SUCCESS` | コマンドまたは投稿の成功確定済み。再実行しない |
| `FAILED` | 候補なし、権限・引数不備、古い管理操作など。再実行しない |
| `UNKNOWN` | 送信結果不明。未投稿の可能性を許容し、自動再送しない |
| `EXPIRED` | 期限超過。配信しない |
| `SKIPPED` | 投稿先が許可対象外、または設定変更・停止。配信しない |

管理操作は通常 QUEUED → RUNNING → NOTIFYING → SUCCESS、管理・手動操作の失敗通知は NOTIFYING → FAILED になります。NOTIFYING ではアプリ生成の案内文 notification_text と最終状態 completion_status（SUCCESS / FAILED / EXPIRED）を保存します。通知の再試行で操作自体は再適用しません。pingもワーカーで QUEUED → RUNNING → NOTIFYING → SUCCESSへ進みます。引数・権限不正はコマンド履歴だけへ記録します。通知期限後は保存済み業務結果を維持し、resultにnotification_expiredを記録します。`status` はアプリケーション内では `valueobjects/HistoryStatus`、DynamoDB上ではその文字列値として扱います。容量超過による送信拒否が確定した場合は `SENDING → RUNNING` に戻り、その作品をスキップして引き直します。

zakoも選んだ返答文を既存の `notification_text` に保存し、`completion_status="SUCCESS"` を設定します。actionは `{"command":"zako","sub_command":""}` です。通知の再試行では同じ本文を使い、その本文に対応する画像を送信時に選択します。画像名・画像データは保存しません。新しい履歴属性・テーブル変更・データ移行は不要です。[zakoの仕様](zako.md)

`SENDING` の保存時には元投稿の識別情報・URLを持ち、Components V2の公開送信成功時に `posted_message_id` と実投稿時刻を `DELIVERED` とともに保存します。本文・添付バイト列・署名付きCDN URLは履歴へ保存しません。通知だけの再開では公開投稿を繰り返しません。送信結果不明や送信中断は `UNKNOWN` とします。旧 `details_payload_json` / `details_message_id` が残る履歴でも追加投稿はせず、既存の `DELIVERED` は完了処理だけを再開します。

```json
{
  "PK": "GATCHA_HISTORY|222222222222222223|222222222222222222|MANUAL",
  "SK": "0001767225600000|777777777777777777",
  "job_id": "777777777777777777",
  "timestamp": 1767225600000,
  "guild_id": "222222222222222223",
  "channel_id": "333333333333333334",
  "source_guild_id": "222222222222222222",
  "mode": "MANUAL",
  "status": "SUCCESS",
  "leaseUntil": 1767225680,
  "source_channel_id": "333333333333333333",
  "message_id": "444444444444444444",
  "source_url": "https://discord.com/channels/222222222222222222/333333333333333333/444444444444444444",
  "posted_timestamp_ms": 1767225601000,
  "posted_at": "2026-01-01T00:00:01+00:00",
  "posted_message_id": "666666666666666666"
}
```

JSON例の時刻とIDは説明用です。Discord送信とDynamoDB更新は一括確定できません。`DELIVERED` の成功確定と `SENDING` の確認はジョブ期限判定より先に行います。`UNKNOWN` は実投稿と照合して判断し、機械的にリセットしないでください。

## 配信ロック

配信ロックは投稿先・登録元・手動／自動ごとに取得し、`owner` にジョブID、`until` に取得時刻から80秒後を保存します。アイテムがない、または期限切れの場合だけ条件付きPutで取得し、自分が所有する場合だけ削除します。管理操作はこのロックを取得しません。

キーには次の値を保存します。

- `PK`: `LOCK|<destination-guild-id>|<source-guild-id>|<mode>`。投稿先ギルドと元作品の登録元ギルドのDiscord IDに、手動の `MANUAL` または自動の `AUTO` を連結します。投稿履歴と同じ区分で配信を排他制御します。
- `SK`: `STATE` の固定値です。区分ごとに1件のロックを保持し、所有するジョブIDはキーではなく `owner` 属性へ保存します。

## 主なアクセスパターンと保持

`repositories/DynamoRepository` の共通処理が強い整合性の読み取り、Queryのページング、管理世代を比較した保存を担当します。Scanやインデックスは使いません。受付・ワーカーは種別別Repositoryを通じて作品・設定・履歴を読み書きし、定時起動Lambdaは `TimerRepository.list_active` とSQS送信を行います。受付はObjectTableのGet/Query/Put/Update/DeleteとMasterTableのDISCORD#読取を許可し、SQS送信権限は持ちません。

TTLや定期削除はありません。登録元・作品の解除は無効化、タイマー停止は停止世代の保存です。ロックは解放時に削除し、履歴は処理後も残ります。`leaseUntil` と `until` はアプリケーション上の判定時刻です。旧クールダウンの `COOLDOWN#` アイテムが残っていても参照・更新せず、抽選を制限しません。

元投稿本文、添付本体、署名付きCDN URL、投稿者名・アイコンは配信時に取得し、DynamoDBへ保存しません。Interaction Token、アプリケーションID、受付時刻・期限はSQSで引き継ぎます。履歴へは上記の必要なメタデータと既知の管理操作対象だけを保存し、Tokenやジョブ本文全体は保存しません。Bot TokenはParameter StoreのSecureString、Discord IDとWebメンバーIDの対応はBot所有のMasterTableで管理します。

## Repositoryの分担

`lambda/adapters/outbound/dynamodb/` にデータ種別ごとのRepositoryを定義します。`aitc-web-infra/aitc_dynamodb/repositories/` と同様に共通の `DynamoRepository` を継承し、キー生成・保存形式・DynamoDB条件式を内部へ集約します。呼出側はギルドID・チャンネルID・メッセージIDなどを渡し、戻り値のデータには `PK` / `SK` を含めません。

アイテムを返す取得処理と履歴の `claim` は、辞書ではなく `valueobjects/` に定義した変更不可のValueObjectを返します。単一取得で未登録の場合や処理権を取得できない場合は `None`、一覧取得はValueObjectのリストです。DynamoDBの数値はPythonの `int` に変換し、不正な保存値は例外にします。

| Repository | 取得アイテムの型 |
| --- | --- |
| `SourceChannelRepository` | `SourceChannel` |
| `WorkRepository` | `Work` |
| `TimerRepository` | `Timer`。`slots` は `ScheduleSlot` のタプル |
| `GatchaHistoryRepository` | `GatchaHistory` |
| `SlashCommandsHistoryRepository` | `SlashCommandsHistory`。`action` は `CommandAction`、`target_slots` は `ScheduleSlot` のタプル |
| `MemberMappingRepository` | `MemberMapping`。`resolve` はメンバーIDの文字列または `None` |

呼出側は `work.message_id` や `history.status` のように属性を参照します。履歴の `lease_until` は保存属性 `leaseUntil` に対応します。停止済みの `Timer` では投稿先チャンネル・登録元が `None`、`slots` が空タプルになり、未確定の履歴項目も `None` で表します。配信ロックの操作はアイテムを返さず、既存の成功・競合判定を維持します。

| 種別 | Repository | 主な操作 |
| --- | --- | --- |
| 登録元チャンネル | `SourceChannelRepository` | `find_by_id`、`list_active`、`save` |
| 登録作品 | `WorkRepository` | `find_by_id`、`list_by_channel`、`save`、`disable` |
| 自動投稿設定 | `TimerRepository` | `find_by_guild`、`list_active`、`save`、`stop` |
| 投稿履歴・実行状態 | `GatchaHistoryRepository` | `find_by_job`、`claim`、`update`、`list_recent_successes`、`complete_delivery` |
| 全コマンド履歴・実行状態 | `SlashCommandsHistoryRepository` | `receive`、`find_by_job`、`claim`、`update`、`update_pending` |
| 配信ロック | `DeliveryLockRepository` | `acquire`、`release` |
| メンバー対応表（MasterTable） | `MemberMappingRepository` | `find_by_discord_id`、`resolve`、`save`、`delete` |

`JobHistoryRepository` は、生成時刻で固定したキー、リース取得、更新可能属性とaction mapの検証を共有します。ガチャ投稿、月替わり・周年投稿、コマンドの履歴区分は、それぞれのRepositoryが決めます。履歴の更新ではTokenやジョブID・生成時刻の書き換えを受け付けません。

`runtime.aws()` は同じDynamoDBテーブルを使う `GatchaRepositories` を遅延生成・再利用します。`Service` と各handlerはこのRepository群を受け取り、DynamoDB SDKやキーを直接扱いません。条件付き更新の競合は、管理操作なら未適用、処理権取得なら取得不可、ロック取得なら再試行として返し、それ以外のDynamoDB例外は伝播させます。

更新時の状態遷移と旧版への切り戻しの注意は [コードの責務と変更の進め方](code-structure.md) を参照してください。
