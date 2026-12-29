# 月替わり・周年投稿

毎月1日と5月9日の午前0時（JST）に、AITCサーバーの指定チャンネルへ投稿します。1月の年と周年数は予定時刻のJST年から求めます。AITCサーバーの稼働開始は2021年です。[issue #20](https://github.com/A-ITC/aitc-discord-bot/issues/20)

## 設定と確認

1. 既存環境を更新するときは、設定JSONの `GatchaSourceGuildId` の値を `AITCGuildId` に移します。値は `AllowedGuildIds` に含めます。アプリスタックの同じ更新でCloudFormationパラメーターとLambda環境変数（`AITC_GUILD_ID`）を切り替えます。
2. 自動投稿を有効にする環境では、AITCサーバー内の投稿先IDを `AnnouncementChannelId` に設定します。省略または空文字列の場合は、月替わり用と周年用のスケジュールが無効です。
3. アプリスタックを更新し、`scripts/sync-commands.ps1` を実行すると、`/scheduled_post` がAITCサーバーに登録されます。既存の指定管理者ロール（`840827308251283456`）を持つアカウントで実行できます。
4. 確認用チャンネルで `/scheduled_post type:ANNUAL` を実行すると、そのチャンネルに実際の文面を投稿します。引数 `type` は `JAN` から `DEC` までの月または `ANNUAL` の13択です。1月の年と周年数は実行時刻のJST年を使います。結果の案内は実行者だけに表示し、成功時に投稿へのリンクを返します。

## 履歴と失敗時の扱い

Schedulerの2本のスケジュールは既存の定時起動Lambda・SQS・ワーカーを使用し、手動実行と同じ `scheduled_post` のStrategyで処理します。自動投稿は、予定時刻から5分以内で安全に再送できる場合に再試行します。

`ObjectTable` の `ANNOUNCEMENT_HISTORY|<guild_id>|monthly` または `ANNOUNCEMENT_HISTORY|<guild_id>|anniversary` で、保存済みの投稿先、`type`、`mode`（`AUTO` または `MANUAL`）、状態を調べられます。成功時は `posted_message_id` を保存します。自動投稿の重複は予定時刻と投稿種別、手動投稿の重複はInteraction IDで判定します。

`UNKNOWN` はDiscordへの送信の成否が不明な状態です。自動再送は停止するので、投稿先チャンネルで配信の有無を確認してください。
