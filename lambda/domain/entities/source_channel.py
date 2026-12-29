from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SourceChannel:
    """作品の登録元チャンネルと、その有効状態を表す不変の値。
    管理操作の順序判定に使う世代情報を保持する。
    登録元ギルドの区分はRepositoryの取得・保存キーで指定する。"""

    channel_id: str
    active: bool
    revision: str | None = None
