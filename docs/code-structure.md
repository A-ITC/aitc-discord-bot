# コードの責務と変更の進め方

Discordの受信処理はInteraction TypeごとにUsecaseを分けます。アダプターが署名・受信形式・実行元を検証してDTOへ変換し、各Usecaseが応答・業務Serviceの呼び出し・履歴保存や再試行・最終返信を制御します。[Usecaseのシーケンス](sequences/usecases.md) と [コマンド別のシーケンス](sequences/README.md) を参照してください。

| 入口 | Usecase | DTOファイル（application/dto/） |
| --- | --- | --- |
| PING（Type 1） | `DiscordPingUseCase` | `discord_ping_usecase_dto.py` |
| APPLICATION_COMMAND（Type 2） | `DiscordSlashCommandUseCase` | `discord_slash_command_usecase_dto.py` |
| MODAL_SUBMIT（Type 5） | `DiscordModalUseCase` | `discord_modal_usecase_dto.py` |
| 定時起動 | `CommandSchedulerUseCase` | `command_scheduler_usecase_dto.py` |

Usecaseのクラス名はCamelCase、ファイル名はsnake_caseとし、DTOはそれぞれ `<UseCaseクラス名>Input`・`<UseCaseクラス名>Output` と命名します。例えば `DiscordPingUseCaseInput`・`DiscordPingUseCaseOutput` です。APPLICATION_COMMANDにはSlash Commandとユーザー・メッセージのコンテキストメニューを含めます。MESSAGE_COMPONENT（Type 3）とAPPLICATION_COMMAND_AUTOCOMPLETE（Type 4）は引き続き未対応として拒否します。

mailは `adapters/inbound/discord/mail.py` で入力を変換します。`/mail send`・`/mail config` は `DiscordSlashCommandUseCase`、モーダル送信は `DiscordModalUseCase` が制御します。業務処理はそれぞれ `MailCommandService` の窓口確認・モーダル生成・設定操作と、`SendMailService` の最新窓口確認・重複防止・権限検証・投稿・履歴更新へ委譲します。両Serviceは `application/services/mail_destination.py` と `ports/mail.py` を共有します。Usecase同士は呼び出しません。[mailの仕様](mail.md)を参照してください。

Discordの入力形式、業務上の操作、実行状態、保存・通信を境界で分けます。AWSクライアントの生成やキャッシュは入口側で行い、処理へ必要な依存を渡します。

## 配置と依存方向

`adapters → application → domain` を基本とし、Domain の Strategy は Domain の型と `ports` にだけ依存します。`composition.py` が具体実装を組み立てます。Lambda ハンドラーは Python の予約語 `lambda` をパッケージ名に追加せず、`adapters/inbound/` に配置します。

| 配置（lambda/ からの相対パス） | 責務 |
| --- | --- |
| adapters/inbound/*_handler.py | HTTP・SQS・Scheduler の入口、外部イベントの解析、境界の応答 |
| adapters/inbound/discord/command_mapper.py | 受付でDiscordの階層・引数型を検証してnameを平坦化し、必須のoptions辞書へ変換。HTTP・SQSの共通入力変換でCommandを生成 |
| adapters/inbound/discord/snowflake.py | Snowflake の形式検証、生成時刻の抽出、既定アバター番号の計算 |
| adapters/inbound/sqs/worker_input.py | kindでcommand・scheduledを選択して本文を検証し、平坦な利用者コマンドを内部形式へ変換 |
| application/usecases/ | Interaction Typeごとの受付から最終返信、定時コマンドの起動 |
| adapters/inbound/scheduler/event_mapper.py | Schedulerの予定時刻を日時へ変換 |
| domain/services/gatcha_rules.py | `scheduled_slot` が予定日時のタイムゾーンと正時を確認し、JSTの投稿枠を返す |
| application/usecases/command_scheduler_usecase.py | `scheduled_slot` と実行窓の確認後にタイマーを取得し、該当する投稿ジョブを投入 |
| application/dto/ | UsecaseごとのInput・Outputと、共通実行入力・実行計画・返信先・描画済みデータの契約 |
| application/services/mail_command_service.py・send_mail_service.py | 問い合わせ先の確認・設定、問い合わせの重複防止・送信・履歴更新 |
| application/services/command_executor.py | 受付ユースケースとSQSワーカーが共有する履歴・実行権・Strategy・通知の調整 |
| application/services/command_planner.py | Strategy の検証結果を共通実行管理へ接続。返信資格情報を Domain に渡さない |
| application/services/execution.py・result_notifier.py | リース、状態遷移、操作結果の通知と通知だけの再試行 |
| application/services/delivery_service.py | 配信ロック・時間予算・送信直前の再確認・公開送信と実行状態の調整 |
| application/services/work_selection_service.py | 配信ごとに `WorkSelection` を作り、候補の取得・選択・除外を行う。削除が確認できた作品だけ登録を無効化する |
| application/services/work_preparer.py | 選んだ作品の元投稿・添付・投稿者情報を取得し、公開内容を準備する |
| domain/services/management_authorization.py | gatchaの管理操作と `/mail config` で共有する実行元サーバーと指定管理者ロールの確認 |
| domain/services/source_channel_service.py | 登録元チャンネルの確認と世代付きの追加・解除 |
| domain/services/work_registration_service.py | 作品の登録・解除に必要な対象確認と世代付き保存 |
| domain/strategies/ | 全コマンドを同じ階層に配置。各 Strategy が引数・権限を検証し、具体的な操作を定義 |
| domain/strategies/command_dispatcher.py | name の完全一致で一つの Strategy を選ぶ |
| domain/entities/ | 作品・登録元・タイマー・実行履歴 |
| domain/value_objects/・services/ | Command、返信情報を持たない CommandContext・HistoryIdentity、曜日・投稿枠、業務ルール |
| ports/ | 保存・取得・公開・通知・キュー・実行状態のインターフェース |
| ports/execution.py・delivery.py | 通知用・配信用・ワーカー用の実行状態契約、配信履歴の照会、所有者付きロック |
| adapters/outbound/discord/gateway.py | RESTの辞書を取得情報の型へ変換し、Discord固有エラーを意味別の例外へ変換 |
| adapters/outbound/discord/presenters/ | 結果ごとのDiscord表示変換。gatcha_result.pyはガチャ結果、zako_result.pyは保存済み本文と画像から投稿データを構築。user_display.pyは表示名の整形・アイコンURLの構築を共通化 |
| domain/services/zako_rules.py・domain/strategies/zako_strategy.py | zakoの返答文の抽選と、引数なしコマンドの検証。Strategyは既存コマンドと同じ文字列を返す |
| adapters/outbound/dynamodb/・discord/・sqs/・ssm/ | DynamoDB、Discord HTTP・描画・外部データ変換、SQS、Bot Token取得の実装 |
| adapters/shared/discord/ | Discord のプロトコル Enum・Token の共通形式検証 |
| composition.py | 具体的な依存とコマンド名対応表を組み立て、遅延生成を設定 |

`Command` のフィールドは `name: str` と `options: Mapping[str, Any]` です。例えば `/gatcha timer config` は `name="gatcha timer config"` になります。親・グループ・Leaf・Branch Strategy はありません。各 Strategy は `validate(options, context)` と `execute(arguments, context, execution)` を持ちます。前者は外部 I/O を行わず、必須・未対応引数、値の型・範囲、権限を検証します。後者は実行権の取得後に呼び出します。

Snowflake 固有の正規表現・エポック・ビット演算は `adapters/inbound/discord/snowflake.py` に集約します。Domain と Application は `ports/identifier_validator.py` の契約に依存し、`composition.py` が `SnowflakeValidator` を注入します。`MemberMapping` の検証にもこの契約を使い、検証オブジェクト自体は値オブジェクトの保存項目・比較対象には含めません。

ログは各モジュールで標準の `logging.getLogger(__name__)` を取得し、`info`・`warning`・`error`・`exception` と `extra` を使って直接記録します。JSON整形とレベル制御はLambdaのLoggingConfigが担当します。[ログと調査手順](diagnostics.md)

## データの境界

利用者コマンドはkind=command、自動投稿はkind=scheduledで判定し、メッセージのversion属性は持ちません。受付でDiscordの階層・型タグと値・引数名の重複を検証し、data.nameを平坦化して末端引数を名前から値への辞書にします。data.optionsは必須で、引数がなければ空辞書です。メッセージメニューのtarget_idは維持します。ワーカーでは平坦なdataと引数辞書を検証してCommand(name, options)へ変換し、optionsの省略・旧配列形式は拒否します。旧形式の識別・互換変換は設けません。旧形式専用の権限検証省略も設けません。任意の引数値やTokenを履歴へ保存しません。[契約の詳細](command-execution.md#メッセージの契約)

保存処理には不変のHistoryIdentityを渡します。Interaction TokenとApplication IDは含めません。Webhookの返信先はreply_targetで取り出します。CommandPlannerはコマンドごとに返信先を束縛したReplyDeliveryを持つStrategy群を組み立てます。ReplyDeliveryはDomainから受け取った業務データへApplication内で返信情報を加えてDeliveryServiceへ渡します。Repositoryの辞書入力対応は既存呼び出し・保存契約の互換用で、実行処理はHistoryIdentityを使います。

`command_mapper` が受付でDiscord入力を平坦化し、受付履歴とワーカー実行の両方が平坦な名前から監査用の `CommandAction` を生成します。ワーカーでは `Command(name, options)` も生成します。業務引数が不正でも操作名は境界で抽出し、Application は変換済みの操作情報を使います。受付にはTokenを含まない `HistoryIdentity` を渡し、Application 内では Discord のコマンド種別や option type を解釈しません。

取得Portは `ChannelInfo`・`SourceMessage`・`MemberInfo` を返します。元投稿のDiscord辞書から `OriginalPost` への正規化、チャンネル種別の数値解釈は取得Adapterで完了します。公開Portは `PublishedMessage` を返します。HTTPステータスとDiscordコードはAdapter内で解釈し、Applicationには認証失敗・参照不可・対象なし・入力拒否などの `RejectionReason` を渡します。取得不能の作品は `WorkUnavailable` で候補から除外し、対象メッセージの削除を確認した場合だけ `deleted=True` として登録を無効化します。

## 状態と通知

`NotificationExecution` は通知本文の取得・通知完了・期限切れを、`DeliveryExecution` はスキップ・期限切れ・送信開始・候補の再準備・配信完了を定義します。ワーカーは両契約と実行権・再試行などを統合した `CommandExecution` に依存します。配信履歴照会は `DeliveryHistory`、ロック取得・解放は `DeliveryLocks` に依存し、利用側が具体的なRepositoryを前提にしません。

作品の公開はRUNNING → SENDING → DELIVERED → SUCCESSと進みます。手動抽選は公開の元返信を編集し、自動投稿は新規投稿します。手動の結果リンク通知は行いません。履歴確定の再試行では作品を再送しません。OriginalPostは投稿者・本文・タイムゾーン付き日時・OriginalAttachmentの一覧を持ち、PreparedWorkはComponents V2のペイロードと再添付データを持ちます。画像・動画は元CDN URLのMedia Gallery、その他の添付はアップロードしたFileとして表示し、手動は1回のEdit Original Interaction Response、自動は1回のCreate Messageで公開します。本文・添付・署名付きCDN URLは履歴へ保存しません。送信結果不明や送信中のリース切れはUNKNOWNとして公開投稿の再送を止めます。旧2通方式のDETAILS_SENDINGは再送防止のため読み取りのみ継続し、新しいジョブは使用しません。

ping・管理操作の結果、または失敗理由が決まるとNOTIFYINGへ進み、notification_textとcompletion_statusを同じ履歴へ保存します。通知成功後にSUCCESSまたはFAILEDへ進みます。再配信では保存済みの結果を通知し、管理操作を再適用しません。通知は同じ元メッセージへの同じ内容のPATCHなので、送信結果不明時も通知だけを再試行できます。通知本文はアプリが生成した案内文で、投稿本文やTokenは保存しません。

`/zako` のStrategyも返答文を文字列として返し、Executionが既存の `notification_text` に保存します。ResultNotifierにはコマンド名から表示変換関数への対応表を渡し、成功通知だけ保存済み本文からComponents V2と添付画像を準備します。`presenters/zako_result.py` が本文の種別に合わせた画像を選び、既存のInteractionResponderで元返信を編集します。画像は保存せず、typeAでは再試行時に再抽選します。画像はZIP内の `image/zako/` に置きます。履歴モデル・Repository・実行状態の契約は既存のままです。

受付失敗の更新は専用のrecord_intake_failureを使い、実行中・送信中・通知中・配信済み・終端状態を上書きしません。任意の状態を保存できる低水準updateは、業務処理の状態変更には使いません。

/pingも公開の初回仮応答の後で履歴を保存し、受付Lambda内のCommandExecutorで実行します。PingStrategyのPong生成、SLASH_COMMANDS_HISTORYのリース・NOTIFYING・完了処理を既存ワーカーと共有します。pingはSSM、gatcha設定、MasterTableに依存しません。HTTP本文は初回応答済みの空202です。

## 時間制限と更新時の注意

HTTPのDiscordSlashCommandUseCaseは最大15秒のTimeBudgetを管理操作・通知を含む全実行と再試行で共有し、Lambda残時間から10秒を予約します。drawの内側のTimeBudgetも外側の期限を越えません。SQSでは従来どおり作品一覧と履歴の取得から候補準備・通信までの35秒を共有します。ワーカーのLambda残り時間が短い場合は、状態保存用に10秒を予約して予算を短縮します。HTTPは各読み取り前に残り時間を反映し、送信開始後に期限を超えた場合はUNKNOWNとして扱います。

DynamoDBのキーは維持します。受付・Scheduler・ワーカーには同じ現行メッセージ契約に対応した版を組み合わせます。[更新時の契約](command-execution.md#既存環境への段階的な導入) を参照してください。

Strategy の対応表は `composition.command_dispatcher` が生成します。`CommandPlanner` は選択と検証を行い、Application 内の `ExecutionPlan` に接続します。コールバックは共通実行管理の内部接続であり、Strategy の振る舞いを外から指定するものではありません。各 Strategy が `execute` で操作を選び、登録元チャンネルの追加・解除と作品の登録・解除は対応するDomain Serviceの関数を直接呼びます。登録だけで AWS・SSM へのアクセスは発生しません。

## テストの書き方

業務処理のテストではportsの契約を満たす小さなFakeやMockを直接渡します。抽選方法・時計・時間予算も差し替えられます。compositionからのAWS生成や実HTTPを確認するテストは境界のテストとして扱います。

`tests/` はリポジトリ直下からの対象ファイルの構造に合わせます。たとえば `lambda/domain/value_objects/weekday.py` のテストは `tests/lambda/domain/value_objects/test_weekday.py`、`scripts/build.ps1` のテストは `tests/scripts/test_build.ps1` に置きます。テンプレートは `tests/test_template.py` と `tests/test_stateful_template.py` で検証します。

一つのファイルの振る舞いを検証するケースはそのファイルに対応するテストへ分割します。複数の処理が連携する一連のシナリオは維持し、主なテスト対象のファイルに対応する場所へ置きます。共通のデータ・Fake・fixture は `tests/support/` に置き、テストファイル同士を import しません。たとえば重複ジョブの投稿抑止や通知だけの再試行は `tests/lambda/application/usecases/test_discord_slash_command_usecase.py`、リースの保護は履歴リポジトリのテストで確認します。

Python は `python -m unittest discover -s tests -t . -v` で再帰的に検出します。`-t .` は `tests` をパッケージとして読み込むために必要です。個別に実行する場合も、リポジトリ直下で `python -m unittest tests.lambda.domain.value_objects.test_weekday -v` のようにモジュール名を指定します。全体の検証は `./scripts/test.ps1` を実行します。PowerShell のテストは `tests/scripts/test_*.ps1` から自動で検出します。
