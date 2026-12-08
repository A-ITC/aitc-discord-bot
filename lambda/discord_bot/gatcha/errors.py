"""Exceptions shared by gatcha validation, delivery and persistence."""


class InvalidCommand(ValueError):
    """コマンドの引数や実行条件が業務上の制約を満たさないことを表す。
    メッセージには利用者へ提示できる制御済みの案内文を設定する。
    呼び出し側は同じ不正な要求を自動再試行せず、失敗結果として扱う。"""
    pass


class Retryable(Exception):
    """一時障害や処理権の競合により、後で再試行できることを表す。
    期限や配信状態を維持したまま、SQSの再配信へ処理を引き継ぐ。
    送信結果が不明な公開投稿には使わず、UnknownDeliveryと区別する。"""
    pass


class UnknownDelivery(Exception):
    """公開送信が成立した可能性があり、結果を確定できないことを表す。
    通信断や送信時の障害を、確実な送信拒否と区別する。
    公開投稿の自動再送を止め、重複投稿を防ぐために使用する。"""


class TooLarge(Exception):
    """本文・添付・HTTPデータが許容サイズを超えたことを表す。
    取得や描画の境界で検出した容量制限を、配信処理へ伝える。
    作品の容量超過では、その回の候補から除外して引き直す。"""
    pass


class ExternalOperationRejected(Exception):
    """外部サービスの操作が確実に拒否されたことを表す基底例外。
    送信が成立したか分からない障害とは区別して扱う。
    業務処理は具体的な通信実装に依存せず、失敗通知へ変換できる。"""


class DiscordError(ExternalOperationRejected):
    """Discord APIが返した確実なエラー応答を表す。
    HTTPステータスとDiscord固有のエラーコードを保持する。
    例外文には応答本文や認証情報を含めず、安全な識別情報だけを使う。"""
    def __init__(self, status, code=None):
        self.status, self.code = status, code
        super().__init__(f"discord_http_{status}")


class WorkUnavailable(Exception):
    """元作品を今回の配信に利用できないことを表す。
    取得境界でDiscord固有の権限・存在確認エラーから変換する。
    削除が確定した場合だけdeletedを立て、永続的な無効化を許可する。"""
    def __init__(self, *, deleted=False):
        self.deleted = deleted
        super().__init__("source_work_unavailable")
