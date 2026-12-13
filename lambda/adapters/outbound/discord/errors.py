"""REST層で扱うDiscord固有のエラー。Port境界で意味のある例外へ変換する。"""

class DiscordError(Exception):
    def __init__(self, status, code=None):
        self.status, self.code = status, code
        super().__init__(f"discord_http_{status}")
