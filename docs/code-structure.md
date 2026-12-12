# コードの責務と変更の進め方

Discordの入力形式、業務上の操作、実行状態、保存・通信を境界で分けます。AWSクライアントの生成やキャッシュは入口側で行い、処理へ必要な依存を渡します。

## 配置と依存方向

`adapters → application → domain` を基本とし、Domain の Strategy は Domain の型と `ports` にだけ依存します。`composition.py` が具体実装を組み立てます。Lambda ハンドラーは Python の予約語 `lambda` をパッケージ名に追加せず、`adapters/inbound/` に配置します。

| 配置（lambda/ からの相対パス） | 責務 |
| --- | --- |
| adapters/inbound/*_handler.py | HTTP・SQS・Scheduler の入口、外部イベントの解析、境界の応答 |
| adapters/inbound/discord/command_mapper.py | Discord の階層を空白区切りの name と options map へ変換 |
| adapters/inbound/sqs/worker_input.py | 新旧メッセージを検証し、同じ内部コマンドへ変換 |
| application/usecases/ | 受付、ワーカー実行、自動投稿起動、プロトコル PING |
| application/dto/ | ワーカー入力・実行計画・返信先・描画済みデータの契約 |
| application/services/command_planner.py | Strategy の検証結果を共通実行管理へ接続。返信資格情報を Domain に渡さない |
| application/services/execution.py・result_notifier.py | リース、状態遷移、操作結果の通知と通知だけの再試行 |
| application/services/delivery_service.py・work_preparer.py | 抽選・作品準備・公開送信の調整 |
| domain/strategies/ | 全コマンドを同じ階層に配置。各 Strategy が引数・権限を検証し、具体的な操作を定義 |
| domain/strategies/command_dispatcher.py | name の完全一致で一つの Strategy を選ぶ |
| domain/entities/ | 作品・登録元・タイマー・実行履歴 |
| domain/value_objects/・services/ | Command、返信情報を持たない CommandContext・HistoryIdentity、曜日・投稿枠、業務ルール |
| ports/ | 保存・取得・公開・通知・キュー・実行状態のインターフェース |
| adapters/outbound/dynamodb/・discord/・sqs/・ssm/ | DynamoDB、Discord HTTP・描画・外部データ変換、SQS、Bot Token取得の実装 |
| adapters/shared/discord/ | Discord のプロトコル Enum・Token の共通形式検証 |
| composition.py | 具体的な依存とコマンド名対応表を組み立て、遅延生成を設定 |

`Command` のフィールドは `name: str` と `options: Mapping[str, Any]` です。例えば `/gatcha timer config` は `name="gatcha timer config"` になります。親・グループ・Leaf・Branch Strategy はありません。各 Strategy は `validate(options, context)` と `execute(arguments, context, execution)` を持ちます。前者は外部 I/O を行わず、必須・未対応引数、値の型・範囲、権限を検証します。後者は実行権の取得後に呼び出します。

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

Strategy の対応表は `composition.command_dispatcher` が生成します。`CommandPlanner` は選択と検証を行い、Application 内の `ExecutionPlan` に接続します。コールバックは共通実行管理の内部接続であり、Strategy の振る舞いを外から指定するものではありません。各 Strategy の具体的な操作は自身の `execute` に定義します。登録だけで AWS・SSM へのアクセスは発生しません。

## テストの書き方

業務処理のテストではportsの契約を満たす小さなFakeやMockを直接渡します。抽選方法・時計・時間予算も差し替えられます。compositionからのAWS生成や実HTTPを確認するテストは境界のテストとして扱います。

test_architecture_regressions.pyはリースの保護、操作適用後の通知再試行、警告文からV2への編集、保存障害中のping応答、準備全体と遅いストリームの時間制限を検証します。
