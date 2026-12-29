from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Work:
    """抽選対象として登録されたメッセージを表す不変の値。
    チャンネルID・メッセージID・有効状態・管理世代を保持する。
    本文や添付は保持せず、配信時に元投稿から取得する。"""

    channel_id: str
    message_id: str
    active: bool
    revision: str | None = None
