# コードの責務と変更の進め方

Discordの入力形式、業務上の操作、実行状態、保存・通信を境界で分けます。AWSクライアントの生成やキャッシュは入口側で行い、処理へ必要な依存を渡します。

## 処理を追う順序

| ファイル | 担当すること |
| --- | --- |
| interactions_handler.py | HTTPルーティング、署名検証、応答と安全なログ |
| discord_bot/bootstrap.py | 依存の組み立て。受付用AWSクライアントは初回応答後に遅延生成 |
| interactions.py / gatcha/intake.py | コマンド振り分け、初回応答、履歴受付、ジョブ投入 |
| gatcha/command_parser.py | Discord引数の変換、管理権限確認、操作名の正規化 |
| gatcha/jobs.py | 手動抽選・自動投稿・管理操作のTypedDict、キュー入力検証、保存用のHistoryIdentity |
| gatcha/service.py | ジョブ取得、復旧分岐、処理と通知の調整 |
| gatcha/execution.py | 意味を持つ状態遷移。Repositoryが条件付き更新で競合を防止 |
| gatcha/delivery.py | 抽選・候補の除外、設定の再確認、送信と成功確定 |
| gatcha/preparation.py / models.py | 元投稿・添付情報の正規化、プロフィール解決、ファイル取得、OriginalPostとPreparedWorkの生成 |
| gatcha/render.py | 正規化済み投稿からComponents V2を生成 |
| gatcha/management.py / subcommands.py | 管理操作。各操作は必要なRepositoryだけを受け取る |
| gatcha/notification.py | 操作結果の通知と、通知だけの再試行 |
| gatcha/ports.py | 受付・保存・元投稿取得・配信・メンバー対応の依存契約 |
| gatcha/transport.py / repositories/ | Discord HTTP、DynamoDBの実装 |

## データの境界

キューのJSONキーは従来と同じです。手動抽選はManualDrawJob、自動投稿はAutoPostJob、管理操作はManagementJobとして宣言し、処理開始時にdecode_jobで必須項目と引数を検証します。操作名は一貫してスペース区切りです。

保存処理には不変のHistoryIdentityを渡します。Interaction TokenとApplication IDは含めません。Webhookにはreply_targetで取り出した返信情報だけを渡します。Repositoryの辞書入力対応は既存呼び出し・保存契約の互換用で、実行処理はHistoryIdentityを使います。

元投稿のDiscord辞書は取得境界でOriginalPostへ変換し、描画へ渡します。HTTPステータスやDiscord固有コードを使う判定は取得境界でWorkUnavailableへ変換します。

## 状態と通知

公開投稿はRUNNING → SENDING → DELIVEREDと進みます。自動投稿はその後SUCCESSを確定し、手動抽選はNOTIFYINGへ進み、本人向けの結果リンク通知後にSUCCESSとなります。OriginalPostは投稿者・本文・タイムゾーン付き日時・OriginalAttachmentの一覧を持ち、PreparedWorkはComponents V2のペイロードと再添付データを持ちます。画像・動画は元CDN URLのMedia Gallery、その他の添付はアップロードしたFileとして表示し、1回のCreate Messageで公開します。本文・添付・署名付きCDN URLは履歴へ保存しません。送信結果不明や送信中のリース切れはUNKNOWNとして公開投稿の再送を止めます。旧2通方式のDETAILS_SENDINGは再送防止のため読み取りのみ継続し、新しいジョブは使用しません。

管理操作の反映、手動抽選の公開結果、または失敗理由が決まるとNOTIFYINGへ進み、notification_textとcompletion_statusを同じ履歴へ保存します。通知成功後にSUCCESSまたはFAILEDへ進みます。再配信では保存済みの結果を通知し、管理操作を再適用しません。通知は同じ元メッセージへの同じ内容のPATCHなので、送信結果不明時も通知だけを再試行できます。通知本文はアプリが生成した案内文で、投稿本文やTokenは保存しません。

受付失敗の更新は専用のrecord_intake_failureを使い、実行中・送信中・通知中・配信済み・終端状態を上書きしません。任意の状態を保存できる低水準updateは、業務処理の状態変更には使いません。

/pingもCallbackでPongを先に返し、その後で履歴を記録します。履歴保存が失敗した場合は安全な監査エラーログを残します。HTTP本文は初回応答済みの空202です。

## 時間制限と更新時の注意

TimeBudgetは作品一覧と履歴の取得から候補準備・通信までの35秒を共有します。ワーカーのLambda残り時間が短い場合は、状態保存用に10秒を予約して予算を短縮します。HTTPは各読み取り前に残り時間を反映し、送信開始後に期限を超えた場合はUNKNOWNとして扱います。

DynamoDBのキーとSQSのジョブ形式は変更しません。追加されたNOTIFYINGと通知用属性を旧バージョンは扱えないため、ロールバック時はNOTIFYINGの履歴とキューを先に確認し、更新後コードで通知を完了させてください。履歴を機械的にリセットしないでください。

## テストの書き方

業務処理のテストではportsの契約を満たす小さなFakeやMockを直接渡します。抽選方法・時計・時間予算も差し替えられます。bootstrapのAWS生成や実HTTPを確認するテストは境界のテストとして扱います。

test_architecture_regressions.pyはリースの保護、操作適用後の通知再試行、警告文からV2への編集、保存障害中のping応答、準備全体と遅いストリームの時間制限を検証します。
