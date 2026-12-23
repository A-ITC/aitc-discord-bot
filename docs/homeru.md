# homeru コマンド

`/homeru` は引数なしで実行するSlash Commandです。許可済みサーバーの一般メンバーが利用でき、実行者へのほめ言葉をコマンドへの公開返信で返します。画像・メンションは付けず、本文だけを表示します。DMでは利用できません。[issue #10](https://github.com/A-ITC/aitc-discord-bot/issues/10)

[コマンドのシーケンス](sequences/homeru_command.md) に、ほめ言葉の抽選・保存・返信の流れをまとめています。

## 抽選

以下の13種類から、毎回1つを均等に抽選します。同じ文が連続する場合もあります。

- えらい！
- すごい！
- 神！
- 素晴らしい！
- つよい！
- とてもえらい！
- 最高すぎ
- chu!
- Beautiful!
- Wonderful!
- Very fine
- ここ10年の最高品質を上回る出来
- 最高をはるかに超える腕前

## 実行・再試行

zakoと同じ構成の抽選処理とStrategyを使い、既存の受付Lambda → 共通実行処理で実行します。抽選した文を既存の `notification_text` に保存し、共通のテキスト通知処理で公開の「処理中」表示を更新します。履歴は `SLASH_COMMANDS_HISTORY` に `action={"command":"homeru","sub_command":""}` を記録します。

通知の再試行では保存済みの同じ文を使い、再抽選しません。完了済みの重複ジョブは再送せず、通知期限は既存と同じ890秒です。Bot Token、ガチャ設定、MasterTableは参照しません。

## 導入と確認

1. `./scripts/test.ps1` と `./scripts/build.ps1` を実行し、通常のアプリデプロイを行います。テーブル・IAM権限・statefulスタックの追加変更はありません。
2. `./scripts/sync-commands.ps1 -WhatIf` で対象を確認し、`./scripts/sync-commands.ps1` で `/ping`・`/zako`・`/homeru`・`/gatcha` を登録・更新します。
3. 一般メンバーが `/homeru` を引数なしで実行でき、13候補のいずれかが画像・メンションなしで公開返信されることをDiscord上で確認します。
