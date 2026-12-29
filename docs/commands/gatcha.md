# gatcha コマンドと配信基盤

issue #3 の仕様・運用手順です。`design.md` の `/ping` 初期版に、本書のDynamoDB・SQS・ワーカー・Schedulerを追加します。`/ping` は公開返信し、コマンド履歴を保存します。

[各コマンドと自動投稿のシーケンス](sequences/gatcha_command.md) に、受付・業務処理・履歴保存・返信の流れをまとめています。

## コマンドと権限

| 操作 | 実行場所・権限 | 動作 |
| --- | --- | --- |
| `/gatcha draw [server:aitc]` | 許可済み全サーバーの全メンバー | 実行チャンネルへ作品を公開投稿。クールダウンなし |
| `/gatcha channel add` | AITC、管理者ロール | 実行したチャンネルを作品の登録元に追加 |
| `/gatcha channel remove` | AITC、管理者ロール | 実行したチャンネルの全作品を抽選対象から外す |
| メッセージのアプリメニュー → `gatcha register` | AITC、管理者ロール | 右クリックした投稿を登録 |
| メッセージのアプリメニュー → `gatcha remove` | AITC、管理者ロール | 右クリックした投稿を抽選対象から外す |
| `/gatcha timer config guild:<ID> channel:<ID> day:月曜 hour:09:00 [server:aitc]` | AITC、管理者ロール | 指定サーバーの投稿先・登録元1ギルド・週1枠の曜日・時刻を置換 |
| `/gatcha timer remove guild:<ID>` | AITC、管理者ロール | 指定サーバーの自動投稿設定を削除 |

管理者ロールは **`840827308251283456`** の保持をコード側で判定します。DiscordのAdministrator権限だけでは代用しません。管理コマンドは登録元サーバーだけに登録し、他の許可済みサーバーには `draw` を登録します。管理操作の結果は本人だけに表示します。

登録元は通常のテキスト／アナウンスチャンネルです。スレッドは登録できず、親チャンネルからの許可継承もありません。チャンネルを解除しても作品の登録情報を保持し、再追加すると、個別に解除・無効化されていない作品が抽選対象へ戻ります。作品の登録一覧は手動・自動で共用します。抽選対象は明示的に登録した作品だけで、未登録の投稿を自動収集しません。

手動抽選と自動投稿設定の `server` は登録元の選択リストです。現在の選択肢はAITCのみで、省略時もAITCを使います。自動投稿の1設定につき登録元は1ギルドで、投稿先の `guild` とは別に保存します。

投稿先サーバーは既存の `AllowedGuildIds` で管理します。自動投稿は1サーバー1チャンネル・週1枠です。`day` と `hour` は別々の選択リストで、曜日は月曜〜日曜、時刻は日本時間（JST）の `00:00`〜`23:00` からそれぞれ1つ選びます。分指定や複数選択はできません。上記の例では毎週月曜09:00に投稿します。再実行すると、そのサーバーの投稿先と曜日・時刻をすべて置き換えます。

内部値は曜日が `MON`〜`SUN`、時刻が整数 `0`〜`23` です。投稿枠は `slots` 配列の1要素として保存します。既存データはない前提で、新しいキー・属性形式だけを扱います。

## 抽選と表示

- 選択した登録元ギルドの全有効チャンネルにある登録済み有効作品を集め、作品ごとに等確率で抽選します。有効作品が10件以下なら全作品、11件以上なら同じ投稿先ギルド・登録元ギルド・実行種別の成功履歴の直近10件を除外します。直近は固定のジョブ生成時刻順です。失敗・処理中の履歴や、別の登録元・投稿先・手動／自動の履歴は混ぜません。
- 配信時に元投稿を取得し、最新の本文と添付を使用します。`Unknown Message`（404、Discordコード10008）の作品は情報を残して無効化し、引き直します。権限不足や一時障害を削除と見なしません。
- 取得できない作品、本文も添付もない作品、Components V2の文字数上限を超える作品、再添付できないファイルを持つ作品は、その回だけスキップして引き直します。元投稿の削除を確認した場合だけ登録を無効化します。投稿先の権限・チャンネル不備や添付CDNの403/404は作品の削除と見なしません。候補がなくなった場合は配信せず、手動では実行者へ案内します。
- 手動抽選・自動投稿とも、転送を使わずComponents V2の公開メッセージ1通にまとめます。Container内は、見出し・投稿者情報・元投稿URL・アイコン → 区切り線 → 元投稿本文 → Media Gallery → その他の添付ファイル → 元の投稿日時の順です。本文が空なら本文用Text Displayを省略し、画像・動画がなければ空のMedia Galleryを作りません。対応するWebメンバーがいる場合だけ、最後に区切り線とプロフィールリンクを続けます。`message_reference` は送信しません。表示順は `fcc0d8ad1eaf2ad48d6a69cebe6699e0b016b007` を参考にしています。
- 見出しは「✉️ AITC 作品ランダムガチャ 🎲」、続いて `🎲ガチャ結果`、次の行に `投稿者名さん (<@投稿者ID>) からの投稿` を表示し、その次の行に元投稿のメッセージURLをそのまま表示します。配信時に元投稿のサーバーのメンバー情報を取得し、投稿者名はサーバーニックネーム（`nick`）、Discord全体の表示名（`global_name`）、ユーザー名（`username`）の順に選び、Markdownの特殊文字をエスケープします。メンバーの退会（Unknown Member）や取得権限不足の場合は `global_name` / `username` を使用し、一時的な通信障害は再試行します。抽選元のギルド・チャンネル・メッセージIDから構築したURLを使い、投稿履歴にも同じURLを保存します。メンション通知は抑制します。

- メンション通知は `allowed_mentions: {parse: []}` で抑制します。画像・動画のMedia Galleryには配信時に取得した元投稿のCDN URLをそのまま指定し、ダウンロード・再アップロード・画像動画のサイズによる事前除外を行いません。音声・PDF・ZIPなど、それ以外の添付だけをCDNから取得して再添付し、Fileコンポーネントの `attachment://<filename>` で表示します。Fileコンポーネントは外部URLを直接参照できないためです（[DiscordのMedia Gallery / File仕様](https://docs.discord.com/developers/components/reference#file)）。再添付するファイルは合計24 MiBまで、本文・見出し・日時・プロフィール案内のText Display合計は4000文字までです。投稿先のアップロード上限による確実な拒否でもその回だけ引き直します。本文も添付もない投稿や、埋め込み・スタンプだけの投稿は引き続き対象外です。
- BotのMasterTableからDiscord IDとWebメンバーIDの対応を読み、既存の `/members-only/members/profile?id=<member-id>` にリンクします。未登録ならボタンを省略し、DynamoDBの障害や不正データなら配信前の再試行に回します。

ガチャ結果の表示変換は `adapters/outbound/discord/presenters/gatcha_result.py` の `build_gatcha_result_payload()` が担当します。取得Adapterで正規化した `OriginalPost` と取得済みの補助情報から、見出し・本文・メディア・プロフィールを含むComponents V2のペイロードを構築し、表示文字数の上限を検証します。抽選・情報取得・HTTP送信は行いません。他のコマンドに固有の表示変換が必要になった場合は、`presenters/` に結果ごとのモジュールを追加します。

表示名の選択・Markdown用の整形は `presenters/user_display.py` の `format_display_name()`、アイコンURLの構築は同モジュールの `build_avatar_url()` に分けています。いずれも取得済みのユーザー情報を受け取り、通信を行わず、他のPresenterからも利用できます。

コンポーネントのtypeは `adapters/shared/discord/ComponentType` として保持します。DiscordへのJSON送信時に整数の `.value` へ変換します。定義値は [Discord Component Types](https://docs.discord.com/developers/components/reference#component-types) に合わせています。

## 実行と保存

/pingも共通の公開仮応答・履歴保存を通り、受付内のPingStrategyがPongを公開返信します。共通仕様と更新手順は [全コマンドの受付・実行と移行](command-execution.md) を参照してください。

受付LambdaはDiscordの署名・許可サーバー・共通形式を検証し、全コマンドについてAWS SDKを初期化する前に `POST /interactions/<id>/<token>/callback` で仮応答（type 5）を送信します。`/gatcha draw/channel/timer` と `/ping` は公開の「処理中」表示です。メッセージメニューの `gatcha register/remove` は本人向け応答を維持します。Bot TokenやSSMの取得は不要で、この通信のタイムアウトは2秒です。初回応答はDiscordの3秒制限内に完了する必要があります。

仮応答後にDynamoDBへコマンド履歴を保存し、受付Lambda内で共通実行処理を呼びます。最終返信まで処理してから受信HTTPリクエストに本文なしの202を返します。手動抽選では `PATCH /webhooks/<application-id>/<token>/messages/@original` で公開の仮応答を作品そのものに置き換えます。本文・メディア・添付・プロフィールを含むComponents V2の返信1通が残ります。自動投稿は `POST /channels/<channel-id>/messages` で新規投稿します。失敗時の案内や管理操作の結果も元の仮応答を編集し、Slash Commandでは公開します。HTTP経路ではSQSの3秒遅延・配送待ち・ワーカー起動がなくなります。仮応答後のAWS処理用に受付Lambdaのタイムアウトを25秒、API Gatewayの統合タイムアウトを30秒にしています（[DiscordのCallback API仕様](https://docs.discord.com/developers/interactions/receiving-and-responding#interaction-callback)）。

ロールやコマンド固有の引数は共通実行処理の各Strategyで検証します。不備はコマンド履歴のFAILEDとして保存し、元の仮応答を編集します。Slash Commandでは権限不足・引数不備などのエラーも公開返信です。業務操作には進みません。Callbackの失敗・送信結果不明時も業務処理に進みません。受付失敗の履歴更新は実行中・送信中・通知中の状態を上書きしません。同じInteractionの再受信でDiscordが `40060`（応答済み）を返した場合は、共通履歴とclaimの重複排除を使って受付を再開します。不正なCallback Tokenは共通形式エラーとして外部I/O前にHTTP 400で拒否します。

仮応答後の履歴保存失敗では、可能ならFAILEDを記録して元の返信を編集します。実行中の安全な再試行は同じ呼び出しの残時間内に限定し、通知待ちは保存済み本文だけを再送します。成否不明はUNKNOWN等で保護します。強制終了時には処理中表示・未完了履歴が残る可能性があり、コマンドの自動再配送はありません。[調査・手動復旧](diagnostics.md#httpコマンドの未完了履歴と手動復旧)

共通のEventBridge Schedulerが1時間ごと（JSTの毎正時の枠、柔軟な時間枠OFF）に起動します。設定テーブルから該当するサーバーを選び、配信先ごとのジョブをSQSへ投入します。タイマー設定の世代をジョブに含め、待機中に変更・削除された設定による投稿を止めます。

管理操作はInteraction IDを世代として条件付き保存し、古いキュージョブの再処理で新しい設定を上書きしません。`timer remove` は投稿先・投稿枠を消し、停止世代だけを保持します。これにより、遅れて届いた古い設定ジョブからの復活も防ぎます。

DynamoDBでは登録元を `SOURCES|<source-guild>` / `<channel-id>`、作品1件を `WORKS|<source-guild>` / `<channel-id>|<message-id>` に保存します。元投稿URLは各IDから配信時に構築します。自動投稿設定は `TIMERS` に登録元の `source_guild_id` を持ちます。

保存先とのやりとりは、登録元・作品・自動投稿設定・投稿履歴・コマンド履歴・ロックの各Repositoryを通じて行います。コマンド実行処理やhandlerはキー・DynamoDB条件式を組み立てず、Repositoryの `save`、`find_by_id`、`claim` などを呼び出します。

管理操作は `domain/strategies/` の各コマンド Strategy が担当します。受付で平坦化した空白区切りの名前を完全一致で選択し、各 Strategy が必須引数・型・範囲・権限を検証します。実行権の取得後、チャンネルと作品の管理は各 Strategy が Domain Service の関数を直接呼び、対象確認と保存を委ねます。タイマーの管理は各 Strategy が担当します。各 Strategy は操作結果の返信文を返します。操作反映後に NOTIFYING と結果を保存し、ResultNotifier が返信します。通知の一時障害では操作を再適用せず、保存した結果だけを再通知します。詳しい責務は [コード構成](code-structure.md) を参照してください。

`SLASH_COMMANDS_HISTORY` は `ping` と `gatcha draw` を含む全コマンドの受付・実行結果を保存します。`action` は `{"command":"gatcha","sub_command":"channel add"}` のようなmapとし、pingの `sub_command` は空文字列です。手動抽選はこのコマンド履歴に加え、選ばれた作品と投稿結果を `GATCHA_HISTORY` に記録します。自動投稿は `GATCHA_HISTORY` のみです。

投稿履歴のPKは `GATCHA_HISTORY|<destination-guild>|<source-guild>|<MANUALまたはAUTO>`、コマンド履歴は別のキー種別 `SLASH_COMMANDS_HISTORY|<execution-guild>` です。どちらもSKは16桁ゼロ埋めした生成時刻とジョブIDを `|` で結び、`timestamp` 属性にも同じepochミリ秒を保存します。手動・管理操作はInteraction IDから復元した生成時刻、自動投稿は予定時刻で固定し、再試行でもキーを変えません。独立したジョブ状態アイテムは作らず、全状態をそれぞれの履歴へ保存します。投稿成功応答後に実投稿時刻、元投稿ID・URL、投稿先メッセージIDも記録します。履歴にはTTLを設けず、テーブル削除をRetainし、暗号化とPITRを有効にします。詳細は [DynamoDBデータ設計](data-tables.md) を参照してください。

Interaction ID、または配信先と予定日時から作るIDで重複ジョブを識別します。同じ投稿先・登録元・実行種別の抽選をロックで直列化します。送信前に履歴を `SENDING` にし、Components V2の1投稿が成功した後に投稿IDと `DELIVERED` を保存します。手動・自動ともこの後に `SUCCESS` と `result=completed` を確定します。

- 投稿IDの保存後、手動・自動とも `DELIVERED` → `SUCCESS` と進みます。手動の結果リンク通知は廃止します。履歴の確定に失敗した場合は、保存済みの `DELIVERED` から確定だけを再試行し、作品の再取得・再送を行いません。
- 旧2通方式の `details_payload_json` / `details_message_id` は新規ジョブで保存・使用しません。既存の `DELIVERED` は公開投稿を追加せず完了処理だけを再開します。旧 `DETAILS_SENDING` はリース中には待ち、期限後に `UNKNOWN` として再送を止めます。
- 通信タイムアウト、送信の5xx、送信途中のワーカー停止は `UNKNOWN` として再送を止めます。未配信の可能性を許容し、重複回避を優先する運用です。
- 自動投稿の期限は予定日時から300秒です。SQS再配信でも元の期限を引き継ぎ、期限後は投稿しません。手動の期限は受付時刻とInteraction生成時刻の早い方から14分、通知再試行は同じ基準から890秒までです。
- 配信準備は作品一覧・成功履歴の取得を含む35秒の共通予算で制限し、Lambdaの残り時間から状態保存用の10秒を予約します。HTTPの各読み取りでも残り時間を確認します。
- キュー可視性90秒、ワーカー上限60秒、ジョブとロックのリース80秒です。最大受信回数5回でDLQへ移します。DLQを再投入する場合も、期限と送信状態を確認してください。`UNKNOWN` を機械的にリセットしないでください。

キューはSSEで暗号化します。Interaction Tokenは受付呼び出しのメモリ（既存SQSメッセージではその本文）だけに含め、DynamoDBには保存しません。Bot Tokenは受付・ワーカーがParameter StoreのSecureStringから取得し、Lambda環境変数にはパラメーター名だけを設定します。定時起動LambdaにはToken取得権限を与えません。ログは標準Loggerで短い説明と例外本文・トレースバックを記録し、JSON整形はLambdaに任せます。Bot Tokenの形式をSSM取得時と通信前に検証し、Discord通信の例外本文・チェーン・注記は秘密情報を含まない固定理由へ変換します。受信イベント・Token・投稿本文・添付・APIパスを追加情報へ一括で渡す処理は設けません。[ログと障害調査手順](diagnostics.md)

### Discord APIの失敗を調べる

3つのLambdaロググループから対象時間帯のWARNING／ERRORを検索し、説明と例外トレースを確認します。Discord通信は `operation`・`http_status`・`discord_code` を追加情報として記録します。業務結果はコマンド履歴・配信履歴を確認してください。自動投稿では `Scheduled command processing ended` に保存済みの `business_status`・`reason` と今回の `retry_required` が記録されます。SQSバッチの処理件数と公開投稿の成功を区別してください。ログへのジョブID付与や相関情報の自動管理は行いません。Applicationは `authentication_failed`・`access_denied`・`not_found`・`invalid_request`・`rejected` という意味別の理由を扱います。[CloudWatchの検索例、UNKNOWN・通知期限切れ・DLQの調査](diagnostics.md)

`403`（コード `50001` / `50013` など）はBotのアクセス権・権限、`401` はBot認証、`404` はチャンネル・メッセージの存在、`400`（コード `50035` など）は送信形式を確認します。利用者への案内もHTTPステータスに応じて分けます。変更前の「Discordの権限・チャンネル設定を確認してください。」はすべてのDiscord API拒否で表示されていたため、旧ログの `FAILED` とこの案内文だけでは権限不足と断定できません。エラーコードの意味は [Discord公式一覧](https://docs.discord.com/developers/topics/opcodes-and-status-codes#json-json-error-codes) を参照してください。

## 導入・更新

1. Web側で使用しているメンバーIDとDiscord IDの対応CSVを用意します。BotのMasterTableへの [登録・更新・削除手順](member-mappings.md) を使用し、Web側の逆引きAPIはデプロイしません。
2. `GatchaSourceGuildId` はAITCサーバーIDで、`AllowedGuildIds` に含めます。`WebProfileBaseUrl` は既存WebサイトのHTTPS Originです。`WebLookupApiId`／`WebLookupRegion` は不要です。
3. Discord Developer Portalで **MESSAGE CONTENT INTENT** を有効化します。Botに登録元の閲覧・メッセージ履歴の閲覧、配信先のメッセージ送信権限を付けます。Botが必要な全サーバーに導入されていることを確認します。
4. 既存のBot TokenをSecureStringに保存し、初回は `scripts/deploy-stateful.ps1` で `stateful.template.yaml` の変更セットを作成・適用してObjectTable・MasterTable・SQSを準備します。その後 `scripts/deploy.ps1` でテスト・ビルドとアプリ側の変更セット作成・適用を行い、対応CSVをMasterTableへ登録します。既存環境へのMasterTable追加もstatefulを先に適用します。stateful出力はアプリのパラメーターへ自動で渡します。既存一体型スタックからの移管は [READMEの手順](../README.md#既存スタックからstatefulリソースを移管する場合) を参照してください。AWS SDKも `requirements.txt` の固定版をZIPへ含めます。通常デプロイではDiscordコマンドを変更しません。
5. `scripts/sync-commands.ps1` を明示的に実行してコマンドを登録します。登録元・曜日・時刻の選択リストへの更新時も、Lambdaをデプロイした後にこの同期が必要です。`/ping` と同名upsertを使用し、無関係なコマンドを一括削除しません。
6. AITCの作品チャンネルで `channel add` を実行し、投稿のアプリメニューから作品を登録します。手動抽選と、サーバーを指定した `timer config` を確認します。

更新と切り戻しは [現行メッセージ契約の更新手順](command-execution.md#既存環境への段階的な導入) を参照してください。旧形式SQSジョブの受信・変換には対応しません。

`design.md` とREADMEの旧Bot切り替えは初期 `/ping` 移行時の手順です。旧移行のRestoreは `/ping` だけを新コマンドとして扱うため、gatcha導入後の復旧には本書の手順を使用します。コードを戻す場合はまず `timer remove` で各自動投稿を停止し、キューの処理状態を確認してから、保持した前バージョンのテンプレートとZIPで変更セットを作成します。コマンドを戻す際は保存した定義を個別にupsertし、新コマンドの削除も明示的に行います。DynamoDB・SQSはstatefulスタックで保持します。分離前の一体型テンプレートへ戻す場合は、同じテーブル・キューを重複作成しないよう、READMEのスタック間移管手順を確認してください。

## 受入確認

ローカルテストはAWS・Discordをモックし、外部の投稿や本番設定を変更しません。権限、10/11件の境界、投稿先・登録元・手動／自動の独立、全有効チャンネルの作品集合、待ち時間なしの連続抽選、スレッド除外、削除・容量超過、送信結果不明、履歴確定の再開、固定生成時刻、失敗履歴を挟む成功10件のページング、JSTと設定世代の扱いを確認します。

実環境では、一般メンバーの公開抽選、管理者以外の拒否、元投稿リンク後の本文・画像動画ギャラリー・ファイル・元日時がComponents V2の1通に収まること、Slash Commandの成功・エラーが別メンバーにも見える返信になること、本人向けリンク通知が残らないこと、履歴確定失敗後に作品が再送されないこと、プロフィールの認証付き閲覧、タイマーの置換・停止を確認してください。コールドスタートを含むDiscordの3秒以内の初回応答、定時枠の配信、削除済み投稿の引き直し、CloudWatchの `UNKNOWN` とDLQも確認します。送信とDynamoDBを単一トランザクションにはできないため、`SENDING` のまま止まったジョブは実投稿と照合して判断します。
