"""Discord protocol errors implement the shared rejection contract."""
from domain.errors import ExternalOperationRejected

class DiscordError(ExternalOperationRejected):
    def __init__(self, status, code=None):
        self.status, self.code = status, code
        super().__init__(f"discord_http_{status}")
