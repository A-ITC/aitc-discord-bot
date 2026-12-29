# AITCへの問い合わせ

Slash Commandの受付・モーダル表示・`/mail config` の制御は `DiscordSlashCommandUseCase`、モーダル送信の仮応答・問い合わせ投稿・最終返信の制御は `DiscordModalUseCase` が担当します。窓口の確認・設定は `MailCommandService`、投稿と重複防止は `SendMailService` へ委譲します。[処理のシーケンス](sequences/mail_command.md)も参照してください。

## 利用方法

`/mail send` で「AITCへの問い合わせ」モーダルを開きます。Botの許可済みサーバーの全メンバーが利用でき、DMは対象外です。

カテゴリは「bot、AITC webページへの要望」「AITCメンバーへの要望、質問」「その他」から1つを選択します。本文は1〜4,000文字の複数行入力で、空白・改行だけの入力は拒否します。添付は扱いません。モーダルはCallback type 9で返し、カテゴリと本文をそれぞれLabel（18）内のString Select（3）・Text Input（4）として配置します。

問い合わせはBot全体で共通の1か所へ投稿します。入力中に設定が変わった場合は、送信ボタンを押した時点で取得する最新設定を使用します。未設定の場合はフォームを開く前に本人へ案内します。

投稿にはカテゴリ・本文・送信者名とユーザーID・送信元サーバー名とID・チャンネル名とID・送信日時を掲載します。送信者情報を共有する旨をフォーム内に表示します。メンション通知は抑止し、実行元チャンネルには問い合わせを公開しません。送信完了・入力エラー・送信失敗の案内と処理中表示は本人限定です。

## 共通窓口の設定

```text
/mail config guild:<サーバーID> channel:<チャンネルID>
```

AITCサーバー（既存設定 `GatchaSourceGuildId`）で、指定管理者ロール `840827308251283456` を持つ人だけが実行できます。DiscordのAdministrator権限だけでは実行できません。一般メンバーもsendを利用するためコマンド全体には管理者権限を設定せず、configの実行時に検証します。

送信先は `AllowedGuildIds` 内のサーバーの通常テキストチャンネルに限定します。アナウンス・フォーラム・スレッドは指定できません。Botがそのサーバーに所属し、チャンネルの閲覧・メッセージ送信・埋め込みリンクの権限を持つことをロールとチャンネル上書きから確認します。Botがタイムアウト中なら拒否します。設定保存前と問い合わせ送信時に検証します。窓口の設定済みデータは上書きします。古いInteractionによる設定の巻き戻しは拒否します。

## 保存と障害時の扱い

既存ObjectTableへ次のアイテムを追加します。新しいテーブル・キューは作成しません。

| データ | PK | SK | 保存内容 |
| --- | --- | --- | --- |
| 共通窓口 | `MAIL_CONFIG` | `DESTINATION` | `guild_id`, `channel_id`, `revision` |
| 問い合わせ履歴 | `MAIL_HISTORY` | モーダル送信のInteraction ID | `user_id`, `guild_id`, `channel_id`, `destination_guild_id`, `destination_channel_id`, `category`, `timestamp`, `status`, `message_id` |

本文・表示名・Interaction Tokenは履歴に保存せず、本文をログへ出しません。`timestamp` はInteraction生成時刻のUNIXミリ秒です。`revision` は設定Interaction IDを20桁にゼロ埋めした文字列です。既存テーブルと同じくTTLなしで保持します。これらのmail履歴は専用Repositoryで扱い、`SLASH_COMMANDS_HISTORY` とは別に保存します。

条件付き作成で処理権を一度だけ取得し、`PREPARING` → `SENDING` → `SUCCESS` / `FAILED` / `UNKNOWN` を記録します。成功時は投稿IDも保存します。同じInteractionの重複受信では再投稿しません。投稿には同じInteraction IDのnonceと `enforce_nonce` も指定します。

明確な失敗は `FAILED`、通信断などで届いたか判定できない場合は `UNKNOWN` とし、本人へ異なる案内を返します。結果不明時には自動再送しません。Lambda停止や履歴更新失敗で `PREPARING` / `SENDING` のまま残った履歴も自動再実行せず、送信先を確認して手動で調査します。本文を保存しないため、障害後に本文を復元して再送する機能はありません。結果通知に失敗した場合も再投稿しません。

## 導入と確認

1. `scripts/test.ps1` と `scripts/build.ps1` で確認し、通常の手順でアプリをデプロイします。statefulテンプレートの変更は不要です。
2. `scripts/sync-commands.ps1` で既存コマンドとともに `/mail` を許可済みサーバーへ登録します。
3. AITCの指定管理者が `/mail config` を実行して共通窓口を設定します。
4. 一般メンバーでモーダルのカテゴリ・本文・共有案内を確認し、別の許可済みサーバーからも共通窓口に届くこと、実行元には本人限定で案内されることを確認します。コールドスタートを含め、フォーム表示と送信時の仮応答がDiscordの3秒の初回応答期限に収まることを実環境で確認します。
5. 管理者ロールなし・別サーバーでのconfig拒否、投稿権限を外した場合の失敗案内を確認します。

AWS・Discordの実環境を変更しない自動テストでは、署名付きHTTP受付、モーダル構造と入力検証、管理者制限、権限上書き、最新窓口への送信、重複抑止、結果不明時の停止、本文を保存しないことを確認します。

Discord仕様: [モーダルとコンポーネント](https://docs.discord.com/developers/components/reference)、[権限計算](https://docs.discord.com/developers/topics/permissions)、[メッセージと埋め込み](https://docs.discord.com/developers/resources/message)。
