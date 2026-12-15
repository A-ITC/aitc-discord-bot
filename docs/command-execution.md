# 全コマンドの受付・実行と移行

issue #12の実行契約と、issue #19・2026-12-13の設計合意、およびissue #16のzakoを反映した現行仕様です。`/ping`、`/zako`、`/gatcha`、メッセージメニューの `gatcha register/remove` と未対応コマンドを、同じ受付 → SQS → ワーカーの経路で処理します。Discordの疎通用PING（Interaction type 1）だけは受付で即時に `{"type":1}` を返します。

## 受付と時間制限

`command-intake` は署名、Application ID、許可ギルド、サーバー実行コンテキスト、ID・Token・入力の共通形式に加え、Discord の階層と引数の型タグ・値の整合性を検証し、名前の平坦化と引数の型タグ削除を行います。形式不正は仮応答・履歴保存・SQS 送信前に HTTP 400 で拒否します。管理者ロールやgatchaの曜日・時刻の解釈は行いません。Slash CommandにはCallback APIへ `{"type":5}` を送り、公開の「処理中」表示を開始します。`/ping` と `/gatcha draw/channel/timer` は、成功・業務エラーとも同じ返信を編集して返します。メッセージメニューなどSlash Command以外は `{"type":5,"data":{"flags":64}}` による本人向け応答を維持します。Callback成功後にAWS SDK初期化、SLASH_COMMANDS_HISTORYの受付保存、SQSへの1件の送信を行います。元のHTTPリクエストには空の202を返します。

pingにも既存と同じSQSの3秒遅延を適用します。Bot Tokenは不要で、初回Callbackの通信タイムアウトは2秒です。Discordは初回応答を3秒以内に要求し、Interaction Tokenは15分有効です。[Discord公式仕様](https://docs.discord.com/developers/interactions/receiving-and-responding#interaction-callback)

実処理の期限は受付時刻とInteraction生成時刻の早い方から840秒です。通知だけの再試行は同じ基準から890秒までとし、残り10秒を通信・状態保存用に残します。期限後の未実行ジョブは実処理せず、可能なら元の返信に期限切れを通知してEXPIREDへ進みます。通知期限後は通知を打ち切り、保存済みの業務結果（SUCCESS / FAILED / EXPIRED）と `result=notification_expired` を確定します。自動投稿の実行期限は従来どおり予定時刻から300秒です。

| 障害・拒否 | 表示と履歴 |
| --- | --- |
| 共通形式・署名・実行先が不正 | HTTPで拒否。Callback・履歴・SQSへの書き込みなし |
| Callback失敗・結果不明 | 受付を中止し、履歴・SQSへ進まない |
| 仮応答後の履歴保存失敗 | 「受付処理に失敗」。可能ならFAILED、投入しない |
| SQS送信失敗・結果不明 | 「処理が続く可能性」。可能ならRETRY、ワーカーの実行を許容 |
| ロール・コマンド固有引数が不正 | ワーカーでFAILEDを記録し、元の仮応答を編集。Slash Commandでは公開。業務操作なし |
| 未対応コマンド | ワーカーでFAILED / unsupported_command、元の返信に利用不可を通知 |
| 通知結果不明 | NOTIFYINGの保存済み本文で通知だけを再試行。業務操作を再実行しない。zakoのtypeA画像は再抽選 |

受付エラーの保存はRUNNING・SENDING・NOTIFYING・DELIVERED・終端状態を上書きしません。Callbackと永続化を一括確定することはできないため、その間の強制停止では処理中表示だけが残り得ます。受付のHTTP結果、投入失敗の理由、および履歴を照合します。ワーカーの実行直前には、Tokenを伏せた検証済みSQS本文をINFOで記録します。[検索方法](diagnostics.md#実行するsqs本文を確認する)

## メッセージの契約

送受信元、全属性、JSON 例、SQS の設定は [SQS メッセージ仕様](message.md) を参照してください。

`adapters/inbound/sqs/messages.py` が抽出・JSON送信用の数値化・受信時検証を担当します。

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
| gatcha draw | GatchaDrawStrategy |
| gatcha channel add | GatchaChannelAddStrategy |
| gatcha channel remove | GatchaChannelRemoveStrategy |
| gatcha timer config | GatchaTimerConfigStrategy |
| gatcha timer remove | GatchaTimerRemoveStrategy |
| gatcha register | GatchaRegisterStrategy |
| gatcha remove | GatchaRemoveStrategy |

受付でコマンド名・グループ名・サブコマンド名を空白で結合し、末端引数の型タグを削除して引数辞書とともにSQSへ送ります。受付は選択数・階層・重複引数名・Discordの型タグと値の整合性を確認します。ワーカーの受信境界では平坦な `name` と必須の引数辞書 `options` を検証し、Domain の `Command` を作ります。重複引数を辞書で上書きしたり、空白・大文字小文字を補正して別名を受理したりしません。SQSの重複JSONキーも拒否します。

値の意味は各 Strategy が検証します。例えば曜日が文字列であっても未対応値なら拒否し、hourは整数の0〜23のみを許可します。boolや文字列から整数への暗黙変換は行いません。メッセージメニューは `target_id` を `options["message_id"]` へ変換し、メニュー由来という情報を安全な実行コンテキストへ渡します。Slash Command からの register/remove は引き続き拒否します。

`CommandDispatcher.select(name)` が完全一致で Strategy を選びます。`CommandPlanner` は `validate` を呼んで `ExecutionPlan` を組み立て、`CommandWorkerUseCase` が一度だけリースを取得して実行します。Strategyは生のDiscordコマンド辞書・Token・Application ID・SQS形式を受け取りません。各 Strategy が自身の具体的な操作を定義し、汎用Leaf/Branchや別のSubcommand実装へ実行関数を注入しません。GatchaDrawStrategyと自動投稿は同じDeliveryServiceを共有します。手動抽選にはApplication側のReplyDeliveryをコマンドごとに生成し、Domainの外で返信情報を配信ジョブに結び付けます。

pingは管理権限・gatcha設定・SSM・MasterTableを必要とせず、SLASH_COMMANDS_HISTORYだけでQUEUED → RUNNING → NOTIFYING → SUCCESSと進みます。gatchaの入力・権限エラーもコマンド履歴だけを使います。検証済みdrawは従来のGATCHA_HISTORYで配信状態を管理し、結果をコマンド履歴にも反映します。作品を元の公開返信へPATCHした後はSENDING → DELIVERED → SUCCESSと進み、結果リンクの追加通知は行いません。DELIVEREDからの再開では履歴確定だけを再試行します。結果不明時のUNKNOWN、管理・エラー通知だけの再試行は維持します。

zakoもpingと同じ実行状態・公開の元返信を使い、Bot Tokenやガチャ設定には依存しません。Strategyが選んだ返答文を既存の `notification_text` に保存し、通知時に画像を選んでComponents V2と添付画像を1回のPATCHで送ります。通信エラーや送信後の状態保存失敗による再試行でも同じ本文を使い、typeAでは画像だけ再抽選します。画像は履歴へ保存しません。[zakoの仕様・画像準備](zako.md)

## 既存環境への段階的な導入

通常の `deploy-stateful.ps1` → `deploy.ps1` の手順で導入します。アプリ更新では、受付・Scheduler・ワーカーを現行のメッセージ契約に対応した版で揃えます。受付更新前の配列形式やoptions省略のメッセージは新ワーカーで処理できないため、更新前に旧形式の送信を止め、通常キューの処理を完了させます。DLQの旧形式メッセージも新ワーカーへ再投入しません。旧形式SQSジョブの変換や、旧受付と互換ワーカーを併用する移行経路は提供しません。

公開返信への切り替えでは、旧受付が本人向けに仮応答した処理を完了させてから、受付とワーカーを一緒に更新します。仮応答の公開・本人限定は後から変更できないため、旧受付で作成したジョブを新ワーカーで処理しても公開返信には変わりません。SQSの形式・DynamoDBのキーや既存履歴は変更しません。

関数の論理IDと永続リソースは維持し、物理名は `-command-intake` / `-command-worker` を使用します。HandlerのパスとCodeのZIPは対応させて更新します。FunctionName変更を伴う場合は関数の置換となるため、変更セットでAPI Integration・InvokePermission・GatchaQueueConsumer・IAM・Outputsの参照先を確認します。

## 切り戻し

切り戻し先も、version属性のないcommand・scheduledと、必須のoptions辞書を持つ平坦なコマンドdataに対応している必要があります。旧形式だけを送信する受付への単独切り戻しや、旧SQS形式を受理するワーカーへの依存はサポートしません。実行履歴・通知待ちの状態や永続リソースは、この形式整理のために初期化・削除しません。
