> **Usecase構成の更新:** 現行の入口は `DiscordPingUseCase`、`DiscordSlashCommandUseCase`、`DiscordModalUseCase`、`CommandSchedulerUseCase` に分かれる。各DTOは `<UseCase名>Input`・`<UseCase名>Output`、ファイルは `<usecase名>_dto.py` とする。以下は過去の検討記録であり、現行の責務と配置は [コード構成](code-structure.md) を参照。

> **2026-12-13 メッセージ契約の更新:** command・scheduledのメッセージversionを削除し、kindで判定する。受付でDiscordの階層・引数型を検証し、コマンド名を平坦化して引数のtypeを削除する。data.typeは残す。旧形式の識別・互換変換は設けない。以下の2026-12-12時点の記録にあるversion・階層保持の記述は、この決定で置き換える。現行のJSON契約は [SQSメッセージ仕様](message.md) を参照。

> **2026-12-12 確定・実装済みの変更:** 旧形式SQSジョブへの対応は不要とし、version=1のcommand・scheduledだけを受理する。legacy_job・trusted_legacyと旧ジョブ変換は廃止した。 Strategy は `domain/strategies/` にフラットに配置する。ワーカーの入力境界で `Command(name, options)` に変換し、名前の完全一致で選択する。親子 Strategy・汎用 Leaf/Branch は廃止する。現行仕様は [コード構成](code-structure.md) と [コマンド実行仕様](command-execution.md) を参照。以下は合意前の検討記録であり、配置・親子構造・未確定事項の記載はこの決定で置き換えられている。

# ヘキサゴナルアーキテクチャへのファイル再配置プラン

作成日: 2026-12-12（日本時間）
対象: `aitc-discord-bot` の現在の作業ツリー
関連: [issue #19: フォルダ構成の整備](https://github.com/A-ITC/aitc-discord-bot/issues/19)、[issue #12: コマンド処理とStrategyの整理](https://github.com/A-ITC/aitc-discord-bot/issues/12)

## 1. この計画の結論と前提

既に作成された `lambda/adapters/`、`lambda/application/`、`lambda/domain/`、`lambda/composition.py` を土台に、残っている `lambda/discord_bot/` の処理を責務ごとに移す。単純な移動で済むファイルと、外部形式・業務ルール・処理の調整が混在するために分割が必要なファイルを区別する。

依存方向は `adapters → application → domain` とし、保存・通信は `ports` の契約を介して呼び出す。`composition.py` が具体的なアダプターとユースケースを組み立てる。`domain` から `application`、`adapters`、`composition` を import しない。

これまでの会話で確定している方針は次のとおり。

- 親 Strategy は具体的な子 Strategy に依存する。
- 子への振り分けは親 Strategy 内に定義する。
- 汎用的な Leaf／Branch に外から実行関数・操作を指定して、実際の振る舞いを決める構成を解消する。

**Strategy の配置は未確定であり、本書では `application/strategies/` を推奨する。** 現在の Strategy はコマンド階層・引数・権限を扱い、管理操作や配信を調整するためである。これは issue #19 にある `domain/strategies/` からの提案上の変更で、合意済み事項としては扱わない。`domain/strategies/` を維持する場合の条件は第7節に示す。

本書は実装前の計画である。今回の作業では実装ファイルの移動、import 修正、デプロイを行わない。既存のコマンド仕様、SQS の形式、履歴スキーマ、AWS リソース名は、この再配置のために変更しない。

## 2. 現状の確認結果

| 現在の状態 | 計画への反映 |
| --- | --- |
| 3つのハンドラーは `adapters/inbound/` に移動済み | 内容を薄くし、業務処理を対応するユースケースへ抽出する |
| Repository は `adapters/outbound/` に移動済み | DynamoDB 実装としてまとめ直し、旧相対 import を修正する |
| Strategy は `domain/strategies/` に移動済み | 外部形式とアプリケーション処理への依存を整理してから配置を確定する |
| 11個のモデルは `domain/value_objects/` に移動済み | 値そのものと、識別情報・実行状態を持つモデルを分類する |
| `application/usecases/` の3ファイルは空 | 新規に同名ファイルを増やさず、既存ファイルへ処理を集約する |
| `application/dto/` の3ファイルは説明文だけ | 実際に境界を越える入力・結果の契約を定義する |
| `application/dto/gatcha_scheduler_usecase.py` は DTO 用の名前になっていない | `gatcha_scheduler_dto.py` へ改名する |
| `composition.py` は説明文だけ | 現在の `bootstrap.py` と `runtime.py` の依存生成を引き継ぐ |
| `discord_bot/` に受付、実行管理、通信、描画、設定、業務処理が残る | 下記の対応表に従って分割・移動する |
| `lambda/ports/` がまだ存在しない | 分散している Protocol と不足する契約をまとめる |

移動だけでは動作が戻らない箇所もある。

- 移動済み Repository の `..valueobjects`、`..jobs`、`..budget` などは、新配置で参照先が成立していない。
- Strategy は旧 `commands`、`gatcha`、`valueobjects` の相対 import を保持している。
- `GatchaChannelAddStrategy` は `execute` を二重定義し、未定義の `job` や未 import の名前を参照している。
- `GatchaChannelGroupStrategy.children` はファクトリー関数を保持する一方、呼び出し側は Strategy インスタンスとして `.execute()` を呼んでいる。
- `template.yaml` は移動前のハンドラーパスを指定し、`scripts/build.ps1` も旧ハンドラーと `discord_bot/` だけを梱包対象にしている。
- テスト・管理スクリプト・既存ドキュメントも旧パスを参照している。

以上はファイル内容と参照の確認結果であり、現時点でテストを実行して失敗件数を測った結果ではない。

## 3. 配置の判断基準

| 場所 | 配置するもの | 配置しないもの |
| --- | --- | --- |
| `adapters/inbound/` | API Gateway／SQS／Scheduler のイベント解析、署名検証、外部入力から DTO への変換、HTTP 応答・部分失敗応答 | リース管理、抽選、Repository の操作手順 |
| `adapters/outbound/` | Discord REST／CDN、DynamoDB、SQS、SSM の具体実装、Discord 向け描画 | 業務上の処理順序、コマンドの振り分け表 |
| `adapters/shared/` | 入出力で共用する Discord の形式・ID検証・JSON処理 | 業務処理、Repository 生成 |
| `application/usecases/` | 受付、ワーカー実行、自動投稿起動の一連の処理 | HTTP・AWS SDK の操作 |
| `application/services/` | 実行状態管理、通知、配信、作品準備、権限判定などの協調処理 | 外部形式のシリアライズ、AWS クライアント生成 |
| `application/strategies/` | 親から子への委譲、コマンド固有の入力検証、末端の操作 | 外部から注入された任意の関数への一律委譲 |
| `application/dto/` | ユースケース入力・結果、コマンドコンテキスト、ジョブ・返信先などの境界用データ | 通信クライアント、業務ルール本体 |
| `domain/entities/` | 識別情報を持つ作品・タイマー・登録元・実行履歴のモデル | DynamoDB の PK／SK、HTTP ステータス |
| `domain/value_objects/` | 曜日、投稿枠、履歴状態、操作経路、履歴識別情報など | Discord のリクエスト辞書の解析 |
| `domain/services/` | 抽選候補の絞り込み、投稿枠のルールなど、外部接続不要の業務ルール | Repository・Discord 呼び出しの順序管理 |
| `ports/` | 保存・取得・配信・応答など、アプリケーションが必要とする Protocol | 具体 Repository、boto3、配線用の依存コンテナー |
| `composition.py` | 設定読込、遅延生成、具体実装の注入 | コマンド固有の分岐、JSON変換、通信処理本体 |

`adapters/shared/` は、受付側が `adapters/outbound/discord/` の Enum を import しなくて済むように設ける。Enum が不変であっても、Discord プロトコルの値ならドメインの ValueObject にはしない。

`ports/` は application が所有する契約の置き場とする。必要に応じて application の DTO と domain の型を参照してよいが、application のサービス実装を参照しない。DTO から ports を参照しないことで循環を避ける。

## 4. 推奨する最終構成

以下のツリーは主要ファイルを示す。各 Python パッケージには空または最小限の `__init__.py` を置き、そこに依存生成を隠さない。既存の `lambda/` を import 検索のルートとし、移行と同時に別のルートパッケージを追加しない。

```text
lambda/
├── composition.py
├── adapters/
│   ├── inbound/
│   │   ├── command_intake_handler.py
│   │   ├── command_worker_handler.py
│   │   ├── command_scheduler_handler.py
│   │   ├── http/{request_body,responses}.py
│   │   ├── discord/{verification,interaction_parser,interaction_router,command_mapper}.py
│   │   ├── sqs/{message_decoder,legacy_job_mapper}.py
│   │   └── scheduler/event_mapper.py
│   ├── outbound/
│   │   ├── dynamodb/
│   │   │   ├── dynamo_repository.py
│   │   │   ├── item_converters.py
│   │   │   ├── source_channel_repository.py
│   │   │   ├── work_repository.py
│   │   │   ├── timer_repository.py
│   │   │   ├── job_history_repository.py
│   │   │   ├── slash_commands_history_repository.py
│   │   │   ├── gatcha_history_repository.py
│   │   │   ├── delivery_lock_repository.py
│   │   │   └── member_mapping_repository.py
│   │   ├── discord/{client,http_transport,work_reader,work_publisher,interaction_responder,renderer,post_mapper,errors}.py
│   │   ├── sqs/{job_queue,message_encoder}.py
│   │   └── ssm/bot_token_provider.py
│   └── shared/
│       ├── json_codec.py
│       └── discord/{_integer_type,interaction_type,application_command_type,command_option_type,component_type,identifiers,urls}.py
├── application/
│   ├── usecases/{command_intake_usecase,command_worker_usecase,gatcha_scheduler_usecase}.py
│   ├── dto/{command_intake_dto,command_worker_dto,gatcha_scheduler_dto,command_context,execution_plan,command_message,jobs,reply_target,original_post,prepared_work}.py
│   ├── mappers/{history_identity_mapper,command_history_mapper}.py
│   ├── strategies/
│   │   ├── strategy.py
│   │   ├── command_dispatcher.py
│   │   ├── ping_strategy.py
│   │   ├── command_validation.py
│   │   └── gatcha/
│   │       ├── gatcha_strategy.py
│   │       ├── gatcha_channel_group_strategy.py
│   │       ├── gatcha_channel_add_strategy.py
│   │       ├── gatcha_channel_remove_strategy.py
│   │       ├── gatcha_timer_group_strategy.py
│   │       ├── gatcha_timer_config_strategy.py
│   │       ├── gatcha_timer_remove_strategy.py
│   │       ├── gatcha_register_strategy.py
│   │       ├── gatcha_remove_strategy.py
│   │       └── gatcha_draw_strategy.py
│   ├── services/{execution,result_notifier,delivery_service,work_preparer,management_policy}.py
│   ├── policies/deadlines.py
│   ├── errors.py
│   └── support/time_budget.py
├── domain/
│   ├── entities/{work,source_channel,timer,job_history,gatcha_history,slash_commands_history}.py
│   ├── value_objects/{weekday,schedule_slot,history_status,command_action,history_identity,member_mapping}.py
│   ├── services/{work_selection,schedule_policy}.py
│   └── errors.py
├── ports/{command_history,history_store,source_store,work_store,timer_store,delivery_lock,work_reader,work_publisher,interaction_responder,job_queue,member_lookup,work_preparation,bot_token_provider}.py
└── （移行完了後に discord_bot/ を撤去）
```

`{a,b}.py` は複数ファイルの省略表記であり、実際にその名前のファイルを作らない。`domain/strategies/` は本推奨案では使わず、純粋な業務上の選択アルゴリズムが複数必要になったときに追加する。

issue #19 の `adapters/inbound/lambda/` は、Python の予約語と同名のパッケージを増やさないよう `adapters/inbound/` に読み替える。Lambda ハンドラー用の階層を追加するなら `lambda_handlers/` とするが、今回は移動済みの配置を利用する。

## 5. 現在のファイルからの移動・分割対応表

この節のパスはすべて `lambda/` からの相対パス。

### 5.1 入口・受付・応答

| 現在のファイル | 移動・分割先 | 方針 |
| --- | --- | --- |
| `adapters/inbound/command_intake_handler.py` | 同じ場所 | HTTPルーティング、署名検証の呼出し、安全なログ、HTTP変換に限定。受付ユースケースを composition から取得する |
| `adapters/inbound/command_worker_handler.py` | 同じ場所 + `adapters/inbound/sqs/message_decoder.py` | `Records` の反復と `batchItemFailures` を保持。JSON／メッセージ検証を decoder に分け、1件ずつ worker usecase に渡す |
| `adapters/inbound/command_scheduler_handler.py` | 同じ場所 + `adapters/inbound/scheduler/event_mapper.py` + `application/usecases/gatcha_scheduler_usecase.py` | 日時文字列の解析を mapper へ、実行窓・有効タイマー照合・ジョブ生成・投入を usecase へ抽出する |
| `discord_bot/verification.py` | `adapters/inbound/http/request_body.py`、`adapters/inbound/discord/verification.py` | API Gateway 本文の base64 復元と、Discord 署名・タイムスタンプ検証を分ける |
| `discord_bot/interaction_types.py` | `adapters/inbound/discord/interaction_parser.py` | Discord 数値種別と options 構造を検証する。受信用 Enum は shared から参照する |
| `discord_bot/interactions.py` | `adapters/shared/json_codec.py`、`adapters/inbound/discord/interaction_parser.py`、`interaction_router.py` | 重複JSONキー・非有限値の拒否は shared、JSON解析は parser、プロトコルPING／対応Interactionの判定とHTTPエラー変換は router へ分ける |
| `discord_bot/responses.py` | `adapters/inbound/http/responses.py`、`adapters/outbound/discord/interaction_responder.py` | `RequestError` と HTTP レスポンス生成は inbound。Discord の応答ペイロード生成は outbound へ移す。未使用ヘルパーは参照を調べて削除する |
| `discord_bot/commands/intake.py` | `application/usecases/command_execution_usecase.py` | 仮応答→受付履歴→キュー投入→失敗時の通知・履歴保護を一つのユースケースとして保つ。HTTPのエラー型は application の結果・例外へ置き換え、inbound で変換する |
| `application/usecases/*.py` | 既存の3ファイルを利用 | `CommandExecutionUseCase`、`DiscordPingUseCase`、`GatchaSchedulerUseCase` を定義。共通実行管理は `application/services/command_executor.py` に配置。名前だけのラッパーを新たに積み重ねない |
| `application/dto/command_request.py`、`command_execution_dto.py` | 同じ場所 | 外部イベントから分離した入力・結果を定義する。AWS event／HTTP response を直接DTOにしない |
| `application/dto/gatcha_scheduler_usecase.py` | `application/dto/gatcha_scheduler_dto.py` | 他のDTOと命名を揃え、解析済み日時と投入件数等を定義する |

受付ユースケースの入力には、形式検証済みのコマンド階層・実行者情報・返信先・時刻情報を渡す。管理権限やコマンド固有の意味の検証は worker 側に残す。初回仮応答より前に AWS SDK の初期化・履歴アクセス・SQS投入を行わない。

### 5.2 メッセージ・コンテキスト・実行管理

| 現在のファイル | 移動・分割先 | 方針 |
| --- | --- | --- |
| `discord_bot/commands/messages.py` | `application/dto/command_message.py`、`adapters/inbound/discord/command_mapper.py`、`adapters/inbound/sqs/message_decoder.py`、`adapters/outbound/sqs/message_encoder.py`、`application/policies/deadlines.py`、`application/mappers/command_history_mapper.py` | `CommandData`／`CommandMessage` の契約、Discord入力の抽出、受信時の形式検証、JSON送信形式への変換、期限計算、履歴向けメタデータ付与を分ける |
| `discord_bot/commands/context.py` | `application/dto/command_context.py`、`execution_plan.py` | `CommandContext` と `ExecutionPlan` を分ける。コンテキストには返信資格情報と履歴用情報の境界を明示する |
| `discord_bot/commands/history.py` | `adapters/inbound/discord/command_mapper.py`、`application/mappers/command_history_mapper.py` | Discord階層から安全な操作経路を抽出する処理と、履歴識別情報を組み立てる処理を分ける。HTTPの `RequestError` を内側へ持ち込まない |
| `discord_bot/commands/identity.py` | `domain/value_objects/history_identity.py`、`application/mappers/history_identity_mapper.py` | 不変の識別情報・`is_posting`／`mode` は domain。`from_job` の新旧メッセージ解析は mapper へ出し、domain から messages を import しない |
| `discord_bot/commands/replies.py` | `application/dto/reply_target.py` | `ReplyTarget` と一時的な返信情報の抽出をまとめる。Token を domain の識別情報や履歴保存へ混ぜない |
| `discord_bot/commands/service.py` | `application/services/command_executor.py`、`adapters/inbound/sqs/legacy_job_mapper.py` | Service の共通実行管理を worker usecase の本体にする。JSON／新旧形式判定・旧 action の階層化は受信境界に出す |
| `discord_bot/commands/execution.py` | `application/services/execution.py`、`ports/history_store.py` | `Execution` と `HistoryStore` の契約を分離。リース・条件付き状態遷移の順序を維持する |
| `discord_bot/commands/notification.py` | `application/services/result_notifier.py`、`application/policies/deadlines.py` | 保存結果の再通知・完了確定は service。期限は policy、Webhookのpayload・PATCHは responder adapter に委ねる |
| `discord_bot/gatcha/jobs.py` | `application/dto/jobs.py`、`adapters/inbound/sqs/message_decoder.py`、`legacy_job_mapper.py` | `Job` 系のデータ契約、wire形式の検証、旧ジョブから内部入力への変換を分ける。`HistoryIdentity` の便宜的な再exportは撤去する |

メッセージの移動では、既存の `version=1/kind=command`、`kind=scheduled`、旧 gatcha ジョブの受理条件を維持する。受付とワーカーでコマンド固有の検証を二重実装しない。受信時の型・階層形状チェックと、Strategy の意味・権限チェックを区別する。

メッセージ契約が既存wire形式を表す間は DTO に数値の種別が残ってもよいが、Discord Enum の実装を application へ import しない。内部用のノード種別・入力DTOへの変換は adapter が担当する。未知コマンドや不正なコマンド選択を受付側で追加拒否せず、従来どおり worker が失敗履歴・通知を作れる情報を引き継ぐ。

### 5.3 Strategy・管理操作・入力検証

| 現在のファイル | 移動・分割先 | 方針 |
| --- | --- | --- |
| `discord_bot/commands/dispatcher.py` | `application/strategies/command_dispatcher.py`、`application/errors.py` | トップレベル選択は dispatcher、`UnsupportedCommand` は application の例外へ。コンテキストメニュー正規化は command mapper に出す |
| `domain/strategies/strategy.py` | `application/strategies/strategy.py` | Strategy の契約を application の入力・実行計画と同じ層に置く |
| `domain/strategies/ping_strategy.py` | `application/strategies/ping_strategy.py` | 引数検証と `Pong!` の生成。gatcha設定・Bot Tokenへ依存させない |
| `domain/strategies/gatcha_strategy.py` | `application/strategies/gatcha/gatcha_strategy.py` | draw／channel／timer／register／remove の対応を自身に定義する |
| `domain/strategies/gatcha_channel_group_strategy.py` | `application/strategies/gatcha/gatcha_channel_group_strategy.py` | add／remove の具体的な子を保持し、自身で選択する |
| `domain/strategies/gatcha_timer_group_strategy.py` | `application/strategies/gatcha/gatcha_timer_group_strategy.py` | config／remove の具体的な子を保持し、自身で選択する |
| `domain/strategies/gatcha_channel_add_strategy.py`、`gatcha_channel_remove_strategy.py` | `application/strategies/gatcha/` の同名ファイル | 対応する Subcommand の操作を取り込み、sources／reader 等の型付き依存を受け取る |
| `domain/strategies/gatcha_register_strategy.py`、`gatcha_remove_strategy.py` | 同上 | 対象投稿IDの検証と、登録／無効化の操作を各クラスにまとめる |
| `domain/strategies/gatcha_timer_config_strategy.py`、`gatcha_timer_remove_strategy.py` | 同上 | 引数検証と設定／停止を各クラスにまとめる。投稿枠のルールは domain を使う |
| `domain/strategies/gatcha_draw_strategy.py` | 同上 | 入力検証と配信サービスの呼出しを定義し、抽選・送信の協調処理は共有サービスを使う |
| `domain/strategies/branch_strategy.py`、`gatcha_leaf_strategy.py` | `application/strategies/command_validation.py`、`application/services/management_policy.py` へ必要部分を抽出後に撤去 | 階層形状・引数検証・権限確認を再利用する。汎用 children／operation の注入で振る舞いを決める基底クラスは残さない |
| `discord_bot/gatcha/subcommands.py` | 各末端 Strategy、`application/services/management_policy.py`、`adapters/outbound/discord/work_reader.py` | 6つの業務操作を対応するStrategyへ移す。許可投稿先・世代適用判定は共通policy、Discord channel辞書の型・所属確認は reader adapter に分ける |
| `discord_bot/gatcha/command_parser.py` | `adapters/inbound/discord/command_mapper.py`、`application/strategies/command_validation.py`、`application/services/management_policy.py`、`domain/services/schedule_policy.py` | Discordの `type/value/options` 読取、必須引数チェック、権限・許可先判定、曜日時刻ルールを分離する |

`GatchaChannelAddStrategy` の二重定義を整理する際は、検証をする `execute(context)` と、リース取得後に呼ぶ操作メソッドを明示的に分ける。同名の `execute` を二つ置いて片方を上書きしない。生成方法も `children` にインスタンスを入れる方式へ統一し、実体とファクトリーを混在させない。

### 5.4 ドメインモデル・業務ルール

| 現在のファイル | 移動・分割先 | 方針 |
| --- | --- | --- |
| `domain/value_objects/work.py`、`source_channel.py`、`timer.py` | `domain/entities/` の同名ファイル | 識別対象と有効状態・世代を持つモデルとして分類。外側のRepositoryキーと合わせて識別される現状を明記し、移動時にフィールド・等価性を変更しない |
| `domain/value_objects/job_history.py`、`gatcha_history.py`、`slash_commands_history.py` | `domain/entities/` の同名ファイル | ジョブIDで識別する履歴の不変スナップショットとして分類。DynamoDB変換は外側に保つ |
| `domain/value_objects/weekday.py`、`schedule_slot.py`、`history_status.py`、`command_action.py` | 同じ場所 | 既に適切な分類。`Weekday` の旧errors参照を修正する |
| `domain/value_objects/member_mapping.py` | 同じ場所 | ID検証をモデル自身の純粋な制約として保持。`...config` への依存を除去し、ドメイン内で完結させる |
| `discord_bot/gatcha/domain.py` | 下記の機能別ファイル | 純粋な業務ルールとDiscord／Schedulerの形式処理が混在するため分割する |

`gatcha/domain.py` の関数単位の分割先は次のとおり。

| 要素 | 配置先 |
| --- | --- |
| `candidates`、`choose` | `domain/services/work_selection.py`。候補除外と既定の抽選方法を保持し、テストでは抽選を差し替え可能にする |
| `schedule`、`JST` | `domain/services/schedule_policy.py`。`Weekday`／`ScheduleSlot` を利用する |
| `snowflake`、`interaction_token` | `adapters/shared/discord/identifiers.py`。Discordの外部入力・返信資格情報の形式検証として扱う |
| `source_url` | `adapters/shared/discord/urls.py`。Discord固有URLの組立てを集約する |
| `scheduled_timestamp` | `adapters/inbound/scheduler/event_mapper.py`。Schedulerの文字列形式を解析して日時DTOにする |
| `ADMIN_ROLE_ID` | composition の設定読込と、application の `management_policy.py` で利用。既定値を維持し、domainからDiscordロール定数を取り除く |

`MemberMapping` が保持する識別子の制約と、Discord受信時の snowflake 検証は目的が違う。コード重複を避けるために domain から adapter を呼ぶことはせず、必要ならドメイン側に独立した識別子型を設け、adapterが変換する。

### 5.5 配信・作品準備・描画・通信

| 現在のファイル | 移動・分割先 | 方針 |
| --- | --- | --- |
| `discord_bot/gatcha/delivery.py` | `application/services/delivery_service.py` | Repository・ロック・準備・送信・実行状態の調整なので application に置く。候補選択のルールは domain に委譲する |
| `discord_bot/gatcha/preparation.py` | `application/services/work_preparer.py`、`adapters/outbound/discord/work_reader.py`、`work_publisher.py` | 情報取得・メンバー対応解決の調整をapplicationへ。Discord辞書／HTTPエラーの解釈はreader、Components V2生成と最終送信はpublisherへ移す |
| `discord_bot/gatcha/models.py` | `application/dto/original_post.py`、`prepared_work.py`、`adapters/outbound/discord/post_mapper.py` | `OriginalPost`／`OriginalAttachment` と準備結果をDTOへ分け、`OriginalPost.from_discord` の外部辞書変換はmapperへ出す |
| `discord_bot/gatcha/render.py` | `adapters/outbound/discord/renderer.py` | Components V2、Discord Markdown、アバターURL等は表示先固有。domainには置かない |
| `discord_bot/gatcha/transport.py` | `adapters/outbound/discord/http_transport.py`、`client.py`、`work_reader.py`、`work_publisher.py`、`interaction_responder.py`、`errors.py` | HTTP／multipart／API共通処理と、取得・公開投稿・仮応答／編集のport実装を分ける |
| `discord_bot/gatcha/budget.py` | `application/support/time_budget.py` | 単調時計による予算・ContextVar・`bounded_timeout` を一旦同居させ、通信とRepositoryから共用する。Lambda残り時間の取得と35秒／10秒の設定はcompositionから渡す |

DTOの移動直後は `PreparedWork.payload` を互換のため保持できるが、最終形では `PreparedWork` に元投稿・表示用の補助情報・添付データを持たせ、publisher adapter がrendererを呼ぶ。applicationがDiscordの `components` 配列を組み立てたり、rendererの具体実装を import したりする構成は残さない。取得結果のdict互換もreader／mapperへ閉じ込める。

一つのDiscordクライアントを各port実装で共有してよい。分割の目的は通信の重複実装ではなく、内側に必要な操作と外部形式の変換を分けることである。`WorkReader`／`WorkPublisher` のDTO化に合わせて `WorkPreparer` の入力・戻り値も更新する。

### 5.6 Repository・ports・依存生成

| 現在のファイル | 移動・分割先 | 方針 |
| --- | --- | --- |
| `adapters/outbound/*_repository.py`、`item_converters.py` | `adapters/outbound/dynamodb/` の同名ファイル | 9個のRepositoryとconverterを移し、domain型・ports・時間予算へのimportを更新。converterは現規模では追加分割しない |
| `adapters/outbound/__init__.py` の `GatchaRepositories` | `composition.py` | Repositoryの生成・履歴ストア選択を composition へ移す。具体Repository集合をapplicationへ丸ごと渡さず、必要なportを注入する |
| `discord_bot/commands/ports.py` | `ports/command_history.py`、`interaction_responder.py`、`job_queue.py`、composition の依存生成 | 3つのProtocolを分離。`IntakeDependencies`／`InteractionDependencies` はportではないため、移行後のusecaseコンストラクターへ置き換える |
| `discord_bot/gatcha/ports.py` | `ports/source_store.py`、`work_store.py`、`timer_store.py`、`work_reader.py`、`member_lookup.py`、`work_publisher.py` | 既存の6契約を機能ごとに分ける。Schedulerに必要な `TimerStore.list_active()` も契約に追加する |
| `discord_bot/commands/execution.py` の `HistoryStore` | `ports/history_store.py` | 履歴モデルとTokenを含まない識別情報を使う契約にする |
| 現在は契約がないdelivery locks／作品準備 | `ports/delivery_lock.py`、`work_preparation.py` | `acquire/release` と `prepare` を定義し、DeliveryServiceの未型付け依存を補う |
| 配信履歴の `list_recent_successes` | `ports/history_store.py` の配信履歴用契約 | 共通状態管理用のHistoryStoreと、配信履歴照会用の契約を区別して定義する |
| `discord_bot/bootstrap.py` | `composition.py`、`adapters/outbound/sqs/job_queue.py`、`adapters/outbound/ssm/bot_token_provider.py` | グラフ組立て・遅延生成はcomposition、`SqsJobQueue` の通信はadapter、SSMのToken取得は専用adapterへ分ける |
| `discord_bot/gatcha/runtime.py` | `composition.py`、`adapters/outbound/sqs/job_queue.py`、`message_encoder.py` | 環境変数読込・boto3セッション／Repository生成・キャッシュはcomposition。送信・JSON化・遅延指定はSQS adapterへ出す |
| `discord_bot/config.py` | `composition.py`、`application/dto/command_request.py`、`adapters/shared/discord/identifiers.py` | `from_environment` と検証はcomposition、内側へ渡す実行先制限等は設定DTO。公開鍵は署名検証adapterへ渡し、SNOWFLAKE定数のためだけにconfigを参照しない |
| `lambda/composition.py` | 同じ場所 | 受付・worker・scheduler用の3つのbuild関数を用意する。必要になった依存だけ解決し、import時に外部I/Oしない |
| `discord_bot/__init__.py`、`commands/__init__.py`、`gatcha/__init__.py` | 参照解消後に旧パッケージごと撤去 | 新パッケージ側へ最小の `__init__.py` を置く。旧名での再exportを恒久的に残さない |

`ports/history_store.py` は必要なら共通の `HistoryStore` と配信照会用の `DeliveryHistoryStore` を同じファイルに定義してよい。クラス数だけを理由に小さなファイルを増やさず、変更理由・利用者が異なるときに分割する。

### 5.7 DiscordのEnumと例外

| 現在のファイル・要素 | 配置先・扱い |
| --- | --- |
| `adapters/outbound/discord/{_integer_type,interaction_type,application_command_type,command_option_type,component_type}.py` | `adapters/shared/discord/` の同名ファイル。6ファイルともプロトコル用とし、入出力双方から共用する |
| `adapters/outbound/discord/__init__.py` | 必要なexportだけsharedまたはoutbound側に残す。アプリケーションへの隠れたimport経路にしない |
| `discord_bot/gatcha/errors.py` の `InvalidCommand` | 入力・権限エラーは `application/errors.py`。Weekday等が必要とする値の不正は `domain/errors.py` に分け、Strategyで案内可能なapplicationエラーに変換する |
| `Retryable`、`UnknownDelivery`、`ExternalOperationRejected`、`TooLarge`、`WorkUnavailable` | `application/errors.py`。portを越えて伝える失敗分類として定義する |
| `DiscordError` | `adapters/outbound/discord/errors.py`。HTTP status／Discord code を解釈し、portの契約にある例外分類へ変換する |

`Service` や `WorkPreparer` が HTTP 403／404 や Discord 固有コードを直接判定する状態を解消する。利用者向けの結果文言・失敗種別を維持し、公開投稿の結果不明と通知PATCHの結果不明を区別する。通知PATCHの結果不明は再試行可能、公開投稿の結果不明は重複投稿を防ぐため自動再送しない。

## 6. 推奨案でのStrategyと共通実行管理の関係

親 Strategy のコンストラクターには、例えば `add: GatchaChannelAddStrategy`、`remove: GatchaChannelRemoveStrategy` のように用途を明示した子を渡す。親はその子を自身の属性として保持し、名前と子の対応・階層検証をクラス内に定義する。composition は子を生成して親に渡すが、`{"add": ..., "remove": ...}` の振り分け表を外から渡さない。

末端 Strategy には `SourceStore`、`WorkReader` などの必要なportと設定を注入し、対応する管理操作を自身のメソッドに定義する。`operation: object`、`leaf(strategy, factory)`、任意の実行関数の注入は撤去する。再利用するのは権限・入力検証や配信サービスであり、空の具体クラスを汎用基底クラスの別名として増やさない。

ただし、**業務操作をリース取得前に実行しない**。親から末端への選択と検証で実行対象を確定し、共通worker usecaseが履歴・リース・期限を確認した後に、末端Strategyの操作メソッドを呼ぶ。

`ExecutionPlan` は内部で決めた実行対象を保持する。任意の外部コールバックを受け取る構造から、`run(execution)` 契約を満たす実行対象と検証済み入力を保持する構造への変更を推奨する。Strategy自身の操作を表すための内部的なメソッド参照まで禁止する必要はないが、どの操作を実行するかをコンストラクター引数の関数で切り替えない。

```mermaid
flowchart LR
    IN[Inbound adapter] --> UC[CommandExecutor]
    UC --> DP[CommandDispatcher]
    DP --> GS[GatchaStrategy]
    GS --> CG[GatchaChannelGroupStrategy]
    CG --> ADD[GatchaChannelAddStrategy]
    UC --> EX[Execution / ResultNotifier]
    ADD --> P[ports]
    EX --> P
    OUT[Outbound adapters] -. implement .-> P
    ADD --> D[domain models / rules]
    C[composition.py] -. constructs .-> UC
    C -. injects .-> GS
    C -. injects .-> OUT
```

この図の実線は内側から参照する契約・処理、破線は実装または組立てを表す。選択時には対象変更や公開投稿を行わず、実行時だけRepository・通信portを呼ぶ。

## 7. `domain/strategies/` を維持する場合の代替案

issue #19 の配置を厳密に維持するなら、Strategyの役割を**外部形式を知らない純粋な業務上の選択・検証**に絞る。

- inboundでDiscordの `type/options/target_id` を内部のコマンド入力へ変換する。
- domainのStrategyはdomain型だけを受け取り、検証結果や実行すべき業務操作を表すdomain型を返す。
- Repository・Discordを使った操作、`ExecutionPlan`、返信Token、リース取得、通知はapplicationが担当する。
- 親domain Strategyから具体的な子domain Strategyへの依存と、親内での振り分けは維持できる。

この案では末端Strategyとapplicationの実行処理を別々に用意するため、現在のStrategyに管理操作を集約する推奨案より分割が増える。同じ振り分け表をdomainとapplicationに二重登録しない設計も必要になる。**現在のStrategyを内容そのままでdomainに置き、applicationのDTOや実行管理をimportする案は採らない。**

実装前にこの配置だけは確定する。どちらを選んでも、通信・保存・設定・モデルについての移動／分割方針は共通である。

## 8. 実装する順序と各段階の完了条件

### 段階1: 移動途中の参照とビルド経路を整える

1. 現在の作業ツリーを基準に新旧パス対応を確定する。削除表示の旧ファイルを一律復元せず、移動済みの編集内容を引き継ぐ。
2. パッケージの `__init__.py`、明らかな旧import、Strategyの二重定義・ファクトリー不一致を整理する。
3. `scripts/build.ps1` の梱包対象を新しいパッケージと `composition.py` に切り替え、templateのハンドラーパスと揃える。
4. ハンドラーimportとテスト実行が可能な状態にし、移動途中による失敗と既存の振る舞いの失敗を分けて記録する。

完了条件: 新しい3つのハンドラーをimportでき、ZIPに必要な新パッケージが含まれる。構造変更前の回帰テストを実行できる。途中コミットはデプロイ対象にしない。

### 段階2: domainとportsを独立させる

1. モデルをentities／value_objectsへ分類し、`gatcha/domain.py` と例外を分割する。
2. `HistoryIdentity.from_job` の解析を外へ出し、domainからconfig・messages・adapterへの依存をなくす。
3. Protocolをportsへ移し、現在は暗黙の配信履歴照会・ロック・作品準備・タイマー列挙の契約を補う。
4. DynamoDB Repositoryとconverterの戻り値・importを揃える。保存スキーマや条件付き更新式は維持する。

完了条件: domainだけをAWS／Discord接続なしでimportできる。Repositoryの保存・取得・世代競合・履歴変換のテストが通る。

### 段階3: メッセージ変換とユースケースを分離する

1. DTOを定義し、messages／jobs／history／interactionsの変換処理を境界へ出す。
2. 受付の `accept` を `CommandExecutionUseCase`、共通Serviceを `CommandExecutor` に移す。
3. Schedulerの日時解析と業務手順を分離して `GatchaSchedulerUseCase` を実装する。
4. 外部形式が変わらないことを既存の新旧メッセージ例で確認する。

完了条件: 3ハンドラーがイベント変換と結果変換を担当し、処理本体をusecaseへ委譲する。仮応答→履歴→投入の順序と、SQS部分失敗応答が維持される。

### 段階4: Strategyの配置と操作の所有者を整理する

1. 第6節の推奨案または第7節の代替案を確定する。
2. 親Strategyに子の選択を移し、compositionから振り分け表を除去する。
3. 推奨案ではSubcommandの6操作を各末端Strategyへ移す。汎用Leaf／Branchを検証・権限の共通処理に置き換える。
4. 選択／検証とリース取得後の実行を分離し、例外・通知・履歴管理はworkerに保つ。

完了条件: `/ping`、draw、channel add/remove、timer config/remove、メッセージメニューregister/removeが各階層を通る。親・末端の生成だけではI/Oせず、操作を外部関数の注入で切り替えない。

### 段階5: 出力アダプターとcompositionを仕上げる

1. transport、render、models、preparationを第5.5節に従って分割する。
2. Discord固有のエラー判定と辞書変換をadapterへ閉じ込め、portでDTO・失敗分類を共有する。
3. bootstrap／runtimeをcomposition、SQS、SSMへ分け、依存生成を一本化する。
4. 旧importと旧パッケージを撤去し、テスト・管理スクリプト・ドキュメントを更新する。

完了条件: 内側から具体アダプターをimportしない。pingはSSM／MasterTable／gatcha設定を要求しない。既存の通知再試行・公開投稿の二重送信防止・時間予算のテストが通る。

## 9. ファイル移動と同時に更新する箇所

| 対象 | 必要な更新 |
| --- | --- |
| `template.yaml` | Handlerを `adapters.inbound.command_intake_handler.lambda_handler`、`adapters.inbound.command_worker_handler.lambda_handler`、`adapters.inbound.command_scheduler_handler.lambda_handler` に変更する |
| `scripts/build.ps1` | `lambda/` の新パッケージと `composition.py` を明示的に梱包。旧ルート直下ハンドラーのコピーを撤去。依存インストール、arm64、ハッシュ付き成果物名は維持する |
| `tests/scripts/test_build.ps1`、`tests/scripts/check_artifact.py` | ZIP内の必須パスを新構成に更新。構文確認に加えて、実行環境でHandlerが解決できることを別途確認する |
| `scripts/prepare-command-migration.py` | `worker-first` の旧Handler固定文字列を新ZIPと一致させる。過去ZIPへ戻す場合は、そのZIPに対応する過去Handlerを使う |
| `tests/scripts/test_prepare_command_migration.py`、`tests/test_template.py`、`tests/test_stateful_template.py`、`tests/scripts/test_deploy.ps1`、`tests/scripts/test_deploy-stateful.ps1` | Handler・テンプレート・成果物パスの期待値を更新する |
| `tests/*.py` | importと `patch()` の参照先を変更する。定義元だけでなく、実際に参照されるモジュールをpatchする |
| `tests/lambda/adapters/inbound/test_command_intake_handler.py` | 3つの新Handlerのコールドスタートimportを確認する。不要なSDK／暗号ライブラリーの読込に関する既存条件も維持する |
| `scripts/manage-member-mappings.py` | `MemberMapping`、`MemberMappingRepository` のimportを更新する |
| `README.md`、`docs/code-structure.md`、`design.md` | 新しい責務・依存方向・Strategyの所有者へ合わせる |
| `docs/system-architecture.md`、`command-execution.md`、`new-environment-deployment.md` | Handler、ロール定数、更新・切り戻し手順の旧パスを修正する。画像にコード配置が含まれる場合は画像も更新する |
| `docs/data-tables.md`、`gatcha.md`、`member-mappings.md` | リンク・操作説明を確認し、移動に伴う参照だけ更新する |

Handlerの文字列は新構成のZIPと一緒に更新する。CloudFormationの論理ID、FunctionName、DynamoDB／SQS等の永続リソースはこの再配置で改名しない。旧形式ジョブ・通常キュー・DLQの互換性も維持する。

## 10. 検証項目と完了の判断

実装時には各段階で対応する既存テストを実行し、最終的に `scripts/test.ps1` と実ZIPの検証を行う。今回の計画書作成ではアプリケーションテストを実行していない。

- 依存境界: domainからapplication／adapters／compositionへの参照がない。application／portsから具体的なDiscord・DynamoDB・boto3・環境変数への依存がない。
- 受付: 署名・実行先の共通検証、プロトコルPING、本人向けの仮応答、仮応答後のAWS初期化を維持する。
- メッセージ: 階層を保持した1コマンド1メッセージ、新旧ジョブとscheduledの共存、任意の引数・Tokenを履歴へコピーしないことを維持する。
- Strategy: 全コマンド経路、階層不正、権限・引数不正、生成時のI/Oなしを確認する。旧 `children` 辞書の内部構造だけに依存するテストは、委譲と結果を確認するテストへ改める。
- 実行管理: 重複受信、リース競合、終端履歴保護、期限切れ、古い設定世代の拒否、通知だけの再試行を維持する。
- 配信: 手動／自動でサービスを共有し、送信結果不明をUNKNOWNとして扱う。Components V2、画像・動画URL、その他の添付、取得・送信・保存の時間予算を維持する。
- 成果物: Python 3.13／Linux arm64の依存、ZIP内パス、Handler解決、管理スクリプト、移行テンプレートを確認する。Windows上でLinux用のネイティブライブラリーをimportして検証しない。
- 撤去: `discord_bot` の旧import・相対import・梱包設定・説明が残っていないことを検索する。旧配置の再exportによる恒久的な互換層を作らない。

追加するテストは、依存の逆転・新しいadapter境界・振り分けの責務移動による回帰を確認するものに絞る。ファイル名やフォルダ数だけを固定するテストを大量に増やさない。
