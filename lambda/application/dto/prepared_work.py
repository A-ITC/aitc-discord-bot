"""Prepared output shared by rendering and delivery."""

from dataclasses import dataclass


@dataclass(frozen=True)
class PreparedWork:
    """公開送信の準備を終えた作品の情報をまとめる。
    元投稿の識別情報・URL・Components V2のペイロードと再添付データを保持する。
    準備処理の結果として配信処理へ渡し、ジョブ状態は管理しない。"""

    source_channel_id: str
    message_id: str
    original_url: str
    payload: dict
    files: list
