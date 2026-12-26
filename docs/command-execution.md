# 全コマンドの受付・実行と移行

issue #29により、`/ping`・`/zako`・`/homeru`・全gatchaサブコマンド・メッセージメニューを受付Lambda内で実行します。定時投稿はScheduler → SQS → ワーカーです。切替前のkind=commandもワーカーで受信できます。共通のStrategy・履歴・実行管理・配信・通知を再利用します。

## 受付と時間制限

署名・Application ID・許可ギルド・共通形式・コマンド階層・引数の型を検証して平坦化します。`DiscordSlashCommandUseCase`がSlash Command・メッセージメニューの受付から最終返信までを管理します。Callback APIへのtype=5仮応答、遅延解決した履歴へのreceive、共通サービス`CommandExecutor`によるStrategy実行・最終返信と、その再試行・終了処理を一つのユースケースで調整します。HTTPからSQS用worker_inputは呼びません。初回Callback前にAWS SDK・SSM・Bot Token・作品データは取得しません。接続確認のtype=1だけは即時PONGです。

Slash Commandは公開返信、メッセージメニューはflags=64の本人限定返信を維持します。仮応答後は同じ元返信を編集し、元のHTTPリクエストには処理終了後に空の202を返します。HTTP応答後のバックグラウンド処理は行いません。

受付Lambdaは25秒、API統合は30秒を維持します。Callbackの通信タイムアウトは2秒です。通常処理と再試行は最大15秒かつLambda残時間から10秒を予約した共通予算を使い、drawの内側の予算もこれを越えません。予約時間では最大5秒・Lambda終了前2秒を確保して安全な失敗通知や通知待ちの再開を試みます。AWS SDKの通信上限・再試行にも時間を使うため、強制終了前の確定は保証できません。

安全に再開できるRetryableだけ通常処理を最大3回試み、待機は0.25秒・0.5秒、429はretry_after以上です。残時間に収まらない429や3回目の429では即時再送せず未完了を記録します。予算・回数切れでは共通履歴を再確認し、未実行・安全なRETRYはFAILEDの案内、NOTIFYINGは保存済み結果の通知だけ、DELIVEREDは履歴確定だけを行います。実行中の別呼び出しや終端状態には介入しません。HTTPの再送を自動復旧として期待しません。

| 障害・拒否 | 表示と履歴 |
| --- | --- |
| 署名・共通形式・実行元が不正 | HTTPで拒否、外部I/Oなし |
| Callback失敗・成否不明 | 履歴保存・業務処理を開始しない |
| 仮応答後の履歴保存失敗 | 可能ならFAILEDと受付失敗の案内。実行中・完了済みを保護 |
| コマンド・引数・権限が不正 | 共通実行管理でFAILED、元返信を編集 |
| 通知失敗・結果不明 | NOTIFYINGと保存済み本文で通知だけを再試行 |
| 書き込み等の予期しない例外 | HTTPではRUNNINGから可能ならUNKNOWNへ確定し、業務操作を再適用しない |
| 作品返信の成否不明・SENDING中断 | 既存のUNKNOWN保護で再送を止める |
| 通知失敗の継続・強制終了 | 未完了履歴と実際の状態を手動調査。自動再配送・DLQ回収はない |

Bot Token・MasterTable・ガチャ用依存は必要時にだけ解決します。ping・zako・homeru・入力拒否には不要です。受付にはObjectTable操作・MasterTableのDISCORD#読み取り・対象ParameterのSSM/KMS権限を付与し、SQS送信権限とキューURLは外します。SQSクライアントも実際の送信まで生成しません。Tokenは履歴・DTOのreprへ保存しません。[未完了履歴と手動復旧](diagnostics.md#httpコマンドの未完了履歴と手動復旧)

## メッセージの契約

送受信元、全属性、JSON 例、SQS の設定は [SQS メッセージ仕様](message.md) を参照してください。

`adapters/inbound/discord/command_input.py` が抽出・形式検証・共通DTOへの変換を担当し、SQSのdecoderも再利用します。

| フィールド | 形式 |
| --- | --- |
| kind | コマンドは `command`、自動投稿は `scheduled`。メッセージの version は両方とも持たない |
| id / timestamp | Interaction IDと、そのIDから復元したepochミリ秒の生成時刻 |
| guild_id / channel_id | 実行先のID |
| application_id / token | 元の応答の編集先。履歴には保存せず、SQS本文ログのtokenは伏せる |
| roles | 実行時のロールID一覧。履歴には保存せず、SQS本文ログで確認できる |
| created_at / deadline | 秒単位の受付時刻と実行期限 |
| data | コマンド種別・平坦化した名前・必須の末端引数辞書options・必要時のtarget_id |

`data.type` はApplicationCommandTypeとして残します。受付でDiscordの `options[].type` をCommandOptionTypeとして検証してから削除し、SQSには末端引数のnameをキー、valueを値にした辞書を格納します。`data.options` は必須で、引数がない場合やメッセージメニューでも `{}` を送ります。ワーカーは省略・旧配列形式を受け付けません。メッセージメニューの `target_id` は維持します。`resolved`、ユーザープロフィール、投稿本文などは抽出しません。gatcha固有の登録元・slots・業務引数を共通メッセージの必須項目にしません。

例えばchannel addの `data.name` は `gatcha channel add`、timer configは `gatcha timer config` です。timer configの `data.options` はguild/channel/day/hour/serverのname・valueだけを保持します。曜日から数値のslotsへの変換はGatchaTimerConfigStrategy側で行います。

ワーカーはkind=commandとkind=scheduledを受け付け、それぞれの本文形式を検証します。旧形式の識別・互換変換は設けません。利用者コマンドの振り分けには平坦なdata.nameを使用し、自動投稿はtimer_versionと予定時刻を持つ独立した契約として検証します。timer_versionは設定世代の照合に必要なため残します。形式不正はSQSの部分失敗応答へ返します。

## Strategyと共通実行管理

`composition.command_dispatcher()` が次の完全一致の対応表を生成します。すべての Strategy は `domain/strategies/` の同じ階層に置きます。

| name | Strategy |
| --- | --- |
| ping | PingStrategy |
| zako | ZakoStrategy |
| homeru | HomeruStrategy |
| gatcha draw | GatchaDrawStrategy |
| gatcha channel add | GatchaChannelAddStrategy |
| gatcha channel remove | GatchaChannelRemoveStrategy |
| gatcha timer config | GatchaTimerConfigStrategy |
| gatcha timer remove | GatchaTimerRemoveStrategy |
| gatcha register | GatchaRegisterStrategy |
| gatcha remove | GatchaRemoveStrategy |

受付でコマンド名・グループ名・サブコマンド名を空白で結合し、末端引数の型タグを削除して引数辞書とともに共通実行処理へ渡します。受付は選択数・階層・重複引数名・Discordの型タグと値の整合性を確認します。ワーカーの受信境界では平坦な `name` と必須の引数辞書 `options` を検証し、Domain の `Command` を作ります。重複引数を辞書で上書きしたり、空白・大文字小文字を補正して別名を受理したりしません。SQSの重複JSONキーも拒否します。

値の意味は各 Strategy が検証します。例えば曜日が文字列であっても未対応値なら拒否し、hourは整数の0〜23のみを許可します。boolや文字列から整数への暗黙変換は行いません。メッセージメニューは `target_id` を `options["message_id"]` へ変換し、メニュー由来という情報を安全な実行コンテキストへ渡します。Slash Command からの register/remove は引き続き拒否します。

`CommandDispatcher.select(name)` が完全一致で Strategy を選びます。`CommandPlanner` は `validate` を呼んで `ExecutionPlan` を組み立て、`CommandExecutor` が一度だけリースを取得して実行します。Strategyは生のDiscordコマンド辞書・Token・Application ID・SQS形式を受け取りません。各 Strategy が自身の具体的な操作を定義し、汎用Leaf/Branchや別のSubcommand実装へ実行関数を注入しません。GatchaDrawStrategyと自動投稿は同じDeliveryServiceを共有します。手動抽選にはApplication側のReplyDeliveryをコマンドごとに生成し、Domainの外で返信情報を配信ジョブに結び付けます。

pingは管理権限・gatcha設定・SSM・MasterTableを必要とせず、SLASH_COMMANDS_HISTORYだけでQUEUED → RUNNING → NOTIFYING → SUCCESSと進みます。gatchaの入力・権限エラーもコマンド履歴だけを使います。検証済みdrawは従来のGATCHA_HISTORYで配信状態を管理し、結果をコマンド履歴にも反映します。作品を元の公開返信へPATCHした後はSENDING → DELIVERED → SUCCESSと進み、結果リンクの追加通知は行いません。DELIVEREDからの再開では履歴確定だけを再試行します。結果不明時のUNKNOWN、管理・エラー通知だけの再試行は維持します。

zakoもpingと同じ実行状態・公開の元返信を使い、Bot Tokenやガチャ設定には依存しません。Strategyが選んだ返答文を既存の `notification_text` に保存し、通知時に画像を選んでComponents V2と添付画像を1回のPATCHで送ります。通信エラーや送信後の状態保存失敗による再試行でも同じ本文を使い、typeAでは画像だけ再抽選します。画像は履歴へ保存しません。[zakoの仕様・画像準備](zako.md)

## 既存環境への段階的な導入

1. 更新前に通常キューの可視・処理中メッセージとDLQのkind=command、ワーカーの実行中処理を確認します。元のテンプレート・ZIPを保持します。
2. まずアプリスタックを更新します。statefulのSQS・DLQ・テーブルを削除・再作成する必要はありません。変更セットで受付のIAM・MASTER_TABLE_NAMEと、API・Scheduler・SQSトリガーの参照を確認します。
3. 新規受付は直接実行し、残存commandは既存decoder・共通履歴・claimで重複実行を防いで処理します。通常キュー排出とDLQの対応が完了するまでcommand decoderを削除しません。今回のPRでは削除しません。
4. 実環境でcold/warmを分けて、初回仮応答（3秒未満、内部目標2.5秒未満）と最終表示までを別々に測定します。軽いコマンドの固定3秒待ちの除去、添付付きdrawの成功／エラー処理を確認し、不足なら時間予算・通信タイムアウトを合わせて見直します。ローカルテストでは実レイテンシーを測定できません。

## 切り戻し

保持した同じメッセージ契約対応のテンプレート・ZIPでアプリ側を戻せます。実行済み・通知待ち・UNKNOWNを含む履歴と永続リソースは維持します。受付の権限・環境変数も旧版と組み合わせて戻し、SQS経由へ復帰した場合もInteraction IDによるclaimで実行済み操作を繰り返しません。本PRの作業範囲は実装・テスト・ビルド・PRまでで、デプロイと実測は別工程です。
