# コードの責務と変更の進め方

Discordの入力形式、業務上の操作、実行状態、保存・通信を境界で分けます。AWSクライアントの生成やキャッシュは入口側で行い、処理へ必要な依存を渡します。

## 処理を追う順序

| ファイル | 担当すること |
| --- | --- |
| command_intake_handler.py | HTTPルーティング、署名検証、応答と安全なログ |
| discord_bot/bootstrap.py | 依存の組み立て。受付用AWSクライアントは初回応答後に遅延生成 |
| interactions.py / commands/intake.py | 共通の実行先検証、初回仮応答、履歴受付、ジョブ投入 |
| commands/messages.py / identity.py | 最小限の共通メッセージ・受信検証、Tokenを持たないHistoryIdentity |
| commands/strategy.py / context.py / dispatcher.py | Strategy契約、CommandContext・ExecutionPlan、トップレベルのDispatcher |
| commands/branch_strategy.py / ping_strategy.py | 共通のBranchStrategy、PingStrategyをそれぞれ個別ファイルで定義 |
| gatcha/strategies/ / command_parser.py | 各Strategyを1クラス1ファイルで定義。階層委譲・末端での引数と管理権限検証・業務操作の計画、引数検証ヘルパー |
| gatcha/jobs.py | 従来gatchaジョブの型・検証、自動投稿の契約 |
| commands/service.py | 共通のリース取得、復旧分岐、計画の実行、例外処理と通知の調整 |
| commands/execution.py | 意味を持つ状態遷移。Repositoryが条件付き更新で競合を防止 |
| gatcha/delivery.py | 抽選・候補の除外、設定の再確認、送信と成功確定 |
| gatcha/preparation.py / models.py | 元投稿・添付情報の正規化、プロフィール解決、ファイル取得、OriginalPostとPreparedWorkの生成 |
| gatcha/render.py | 正規化済み投稿からComponents V2を生成 |
| gatcha/subcommands.py | 管理業務操作。各操作は必要なRepositoryだけを受け取る |
| commands/notification.py | 操作結果の通知と、期限内の通知だけの再試行 |
| commands/ports.py / gatcha/ports.py | 共通受付・通知の契約と、gatcha固有の保存・取得・配信・メンバー対応の契約 |
| gatcha/transport.py / repositories/ | Discord HTTP、DynamoDBの実装 |

## データの境界

新しい利用者コマンドはversion=1、kind=commandの共通メッセージです。dataの名前・種別・options階層を維持し、任意の引数値やTokenを履歴へ保存しません。新しい自動投稿はkind=scheduledです。従来のManualDrawJob・AutoPostJob・ManagementJobもdecode_jobで検証し、旧メッセージの受信境界だけで平坦な操作名をStrategy階層へ変換します。[契約の詳細](command-execution.md#メッセージの契約)

保存処理には不変のHistoryIdentityを渡します。Interaction TokenとApplication IDは含めません。Webhookにはreply_targetで取り出した返信情報だけを渡します。Repositoryの辞書入力対応は既存呼び出し・保存契約の互換用で、実行処理はHistoryIdentityを使います。

元投稿のDiscord辞書は取得境界でOriginalPostへ変換し、描画へ渡します。HTTPステータスやDiscord固有コードを使う判定は取得境界でWorkUnavailableへ変換します。

## 状態と通知

公開投稿はRUNNING → SENDING → DELIVEREDと進みます。自動投稿はその後SUCCESSを確定し、手動抽選はNOTIFYINGへ進み、本人向けの結果リンク通知後にSUCCESSとなります。OriginalPostは投稿者・本文・タイムゾーン付き日時・OriginalAttachmentの一覧を持ち、PreparedWorkはComponents V2のペイロードと再添付データを持ちます。画像・動画は元CDN URLのMedia Gallery、その他の添付はアップロードしたFileとして表示し、1回のCreate Messageで公開します。本文・添付・署名付きCDN URLは履歴へ保存しません。送信結果不明や送信中のリース切れはUNKNOWNとして公開投稿の再送を止めます。旧2通方式のDETAILS_SENDINGは再送防止のため読み取りのみ継続し、新しいジョブは使用しません。

管理操作の反映、手動抽選の公開結果、または失敗理由が決まるとNOTIFYINGへ進み、notification_textとcompletion_statusを同じ履歴へ保存します。通知成功後にSUCCESSまたはFAILEDへ進みます。再配信では保存済みの結果を通知し、管理操作を再適用しません。通知は同じ元メッセージへの同じ内容のPATCHなので、送信結果不明時も通知だけを再試行できます。通知本文はアプリが生成した案内文で、投稿本文やTokenは保存しません。

受付失敗の更新は専用のrecord_intake_failureを使い、実行中・送信中・通知中・配信済み・終端状態を上書きしません。任意の状態を保存できる低水準updateは、業務処理の状態変更には使いません。

/pingも初回仮応答の後で履歴を保存し、SQSへ送ります。PingStrategyのPong生成、SLASH_COMMANDS_HISTORYのリース・NOTIFYING・完了処理はワーカーが担当します。pingはSSM、gatcha設定、MasterTableに依存しません。HTTP本文は初回応答済みの空202です。

## 時間制限と更新時の注意

TimeBudgetは作品一覧と履歴の取得から候補準備・通信までの35秒を共有します。ワーカーのLambda残り時間が短い場合は、状態保存用に10秒を予約して予算を短縮します。HTTPは各読み取り前に残り時間を反映し、送信開始後に期限を超えた場合はUNKNOWNとして扱います。

DynamoDBのキーは維持します。SQSの新形式とNOTIFYINGを旧版へ渡さないよう、[ワーカー先行の更新・切り戻し](command-execution.md#既存環境への段階的な導入) を使います。通常キューだけでなくDLQも照合し、履歴を機械的にリセットしないでください。

Strategyの対応表と依存生成はbootstrap.command_dispatcherに集約します。execute(context)はI/Oなしで階層を検証してExecutionPlanを返し、共通Serviceが一度だけ実行権を取得してrunを呼びます。葉から既存subcommands・DeliveryServiceへ接続し、旧ManagementServiceの分岐は削除しています。登録だけでAWS・SSMへのアクセスは発生しません。

## テストの書き方

業務処理のテストではportsの契約を満たす小さなFakeやMockを直接渡します。抽選方法・時計・時間予算も差し替えられます。bootstrapのAWS生成や実HTTPを確認するテストは境界のテストとして扱います。

test_architecture_regressions.pyはリースの保護、操作適用後の通知再試行、警告文からV2への編集、保存障害中のping応答、準備全体と遅いストリームの時間制限を検証します。
