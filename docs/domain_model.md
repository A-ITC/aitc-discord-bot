# aitc-discord-bot ドメインモデル

[`lambda/domain/entities`](../lambda/domain/entities/) と [`lambda/domain/value_objects`](../lambda/domain/value_objects/) の各型を、主要な属性とともに示します。複数の領域に関わる型は各図に掲載しています。

## 凡例

| 表記 | 意味 |
| --- | --- |
| `«Entity»` / `«ValueObject»` | エンティティ / 値オブジェクト |
| `«Enumeration»` | 値オブジェクトのうち、列挙型として定義したもの |
| 実線の白三角 | 継承。三角の先が基底クラス |
| 実線の矢印 | 属性による参照。線上の名前は参照元の属性 |
| 破線 | ID による対応。左右で属性名が異なる場合は `型名.属性名` で示す |
| `?` / `0..1` / `0..*` | `None` を許す型 / 省略可能な参照 / 0 件以上の参照 |

## 履歴・コマンド

```mermaid
classDiagram
    class JobHistory {
        <<Entity>>
        +str job_id
        +int timestamp
        +str guild_id
        +str channel_id
        +str? source_guild_id
        +HistoryStatus status
        +HistoryStatus? completion_status
        +str? result
    }
    class SlashCommandsHistory {
        <<Entity>>
        +CommandAction action
        +str? target_guild_id
        +str? target_channel_id
        +str? target_message_id
        +tuple~ScheduleSlot~ target_slots
    }
    class GatchaHistory {
        <<Entity>>
        +mode: Literal["MANUAL", "AUTO"]
        +str? source_channel_id
        +str? message_id
        +str? posted_message_id
    }
    class HistoryIdentity {
        <<ValueObject>>
        +str job_id
        +int timestamp_ms
        +str guild_id
        +str channel_id
        +CommandAction action
        +str? source_guild_id
        +str? target_guild_id
        +str? target_channel_id
        +str? target_message_id
        +tuple~ScheduleSlot~ target_slots
    }
    class HistoryStatus {
        <<Enumeration>>
        QUEUED
        RUNNING
        RETRY
        NOTIFYING
        SENDING
        DELIVERED
        DETAILS_SENDING
        SUCCESS
        FAILED
        UNKNOWN
        EXPIRED
        SKIPPED
    }
    class CommandAction {
        <<ValueObject>>
        +str command
        +str sub_command
    }
    class ScheduleSlot {
        <<ValueObject>>
        +int day
        +int hour
    }
    class CommandContext {
        <<ValueObject>>
        +str job_id
        +str guild_id
        +str channel_id
        +int timestamp
        +int deadline
        +bool message_menu
    }
    class Command {
        <<ValueObject>>
        +str name
        +options: Mapping[str, Any]
    }
    class CommandArguments {
        <<ValueObject>>
        +values: Mapping[str, Any]
        +str? source_guild_id
    }
    class DiscordId {
        <<ValueObject>>
        +str value
    }
    class IntegerType {
        <<Enumeration>>
    }
    class ApplicationCommandType {
        <<Enumeration>>
        CHAT_INPUT
        USER
        MESSAGE
        PRIMARY_ENTRY_POINT
    }

    JobHistory <|-- SlashCommandsHistory
    JobHistory <|-- GatchaHistory
    JobHistory --> "1" HistoryStatus : status
    JobHistory --> "0..1" HistoryStatus : completion_status
    SlashCommandsHistory --> "1" CommandAction : action
    SlashCommandsHistory --> "0..*" ScheduleSlot : target_slots
    HistoryIdentity --> "1" CommandAction : action
    HistoryIdentity --> "0..*" ScheduleSlot : target_slots
    IntegerType <|-- ApplicationCommandType

    CommandContext .. HistoryIdentity : job_id
    HistoryIdentity .. JobHistory : job_id と HistoryIdentity.timestamp_ms = JobHistory.timestamp
    SlashCommandsHistory .. GatchaHistory : 手動抽選の job_id
```

利用者の操作は `SlashCommandsHistory` に、作品の配信は `GatchaHistory` に記録します。手動抽選では、受付時のコマンド履歴と登録元が確定した後の配信履歴を同じ `job_id` で対応付けます。自動投稿は配信履歴に記録します。

`HistoryIdentity` は操作名と登録元から履歴の保存先を選びます。時刻と `job_id` で履歴を識別し、管理操作の対象は `target_` で始まる属性に記録します。

`Command` は入力された名前と引数、`CommandArguments` は検証済みの引数を表します。履歴には `CommandAction` として操作名を残します。受付時には `ApplicationCommandType` でコマンド種別を判定し、`DiscordId` で ID の形式を検証します。

## ガチャの登録・配信

```mermaid
classDiagram
    class SourceChannel {
        <<Entity>>
        +str channel_id
        +bool active
    }
    class Work {
        <<Entity>>
        +str channel_id
        +str message_id
        +bool active
    }
    class Timer {
        <<Entity>>
        +str guild_id
        +str? channel_id
        +str? source_guild_id
        +bool active
        +str version
        +tuple~ScheduleSlot~ slots
    }
    class ScheduleSlot {
        <<ValueObject>>
        +int day
        +int hour
    }
    class Weekday {
        <<ValueObject>>
        +str value
    }
    class ChannelInfo {
        <<ValueObject>>
        +str id
        +str? guild_id
        +bool is_text
    }
    class SourceMessage {
        <<ValueObject>>
        +str id
        +str channel_id
        +OriginalPost? post
    }
    class OriginalPost {
        <<ValueObject>>
        +str author_id
        +str username
        +str content
        +datetime posted_at
        +tuple~OriginalAttachment~ attachments
    }
    class OriginalAttachment {
        <<ValueObject>>
        +str filename
        +str url
        +str? content_type
    }
    class MemberInfo {
        <<ValueObject>>
        +str? nickname
    }
    class PublishedMessage {
        <<ValueObject>>
        +str id
    }
    class JobHistory {
        <<Entity>>
        +str job_id
        +int timestamp
        +str guild_id
        +str channel_id
        +str? source_guild_id
        +HistoryStatus status
        +HistoryStatus? completion_status
        +str? result
    }
    class GatchaHistory {
        <<Entity>>
        +mode: Literal["MANUAL", "AUTO"]
        +str? source_channel_id
        +str? message_id
        +str? posted_message_id
    }
    class HistoryStatus {
        <<Enumeration>>
    }

    Timer --> "0..*" ScheduleSlot : slots
    SourceMessage --> "0..1" OriginalPost : post
    OriginalPost --> "0..*" OriginalAttachment : attachments
    JobHistory <|-- GatchaHistory
    JobHistory --> "1" HistoryStatus : status
    JobHistory --> "0..1" HistoryStatus : completion_status

    SourceChannel .. ChannelInfo : SourceChannel.channel_id = ChannelInfo.id
    Work .. SourceChannel : channel_id
    Work .. SourceMessage : channel_id と Work.message_id = SourceMessage.id
    GatchaHistory .. Work : GatchaHistory.source_channel_id = Work.channel_id と message_id
    GatchaHistory .. PublishedMessage : GatchaHistory.posted_message_id = PublishedMessage.id
    Timer .. GatchaHistory : 自動投稿の guild_id と channel_id と source_guild_id
```

抽選対象は、有効な `SourceChannel` に属する有効な `Work` です。配信時に `Work` のチャンネル ID とメッセージ ID を使って元投稿を取得します。本文も添付もない場合、`SourceMessage.post` は `None` です。

`Timer` の `guild_id` と `channel_id` は投稿先を表します。登録元は `source_guild_id` で指定します。設定時に `Weekday` の選択値を曜日番号（月曜が 0、日曜が 6）に変換し、JST の時刻とともに `ScheduleSlot` に保存します。

`GatchaHistory` は元投稿の ID と配信後のメッセージ ID を区別して記録します。自動投稿では、ジョブ作成時のタイマーの投稿先と登録元を履歴に引き継ぎます。

## 問い合わせ・会員対応

```mermaid
classDiagram
    class Inquiry {
        <<ValueObject>>
        +str interaction_id
        +str user_id
        +str user_name
        +str guild_id
        +str channel_id
        +int timestamp_ms
        +MailCategory category
        +str body
    }
    class MailCategory {
        <<Enumeration>>
        PRODUCT
        MEMBER
        OTHER
    }
    class MailDestination {
        <<ValueObject>>
        +str guild_id
        +str channel_id
    }
    class MemberMapping {
        <<ValueObject>>
        +str discord_id
        +str member_id
    }
    class OriginalPost {
        <<ValueObject>>
        +str author_id
        +str username
        +str content
        +datetime posted_at
        +tuple~OriginalAttachment~ attachments
    }
    class OriginalAttachment {
        <<ValueObject>>
        +str filename
        +str url
        +str? content_type
    }

    Inquiry --> "1" MailCategory : category
    OriginalPost --> "0..*" OriginalAttachment : attachments
    OriginalPost .. MemberMapping : OriginalPost.author_id = MemberMapping.discord_id
```

`Inquiry` はフォームの入力内容と送信者情報を保持します。重複送信の防止には `interaction_id` を使います。問い合わせ元は `Inquiry` に記録し、送信先は環境共通の `MailDestination` から取得します。

`MemberMapping` は Discord ユーザー ID と Web メンバー ID の対応を表します。ガチャの配信時には元投稿の `author_id` で対応を検索し、プロフィールへのリンクを作成します。
