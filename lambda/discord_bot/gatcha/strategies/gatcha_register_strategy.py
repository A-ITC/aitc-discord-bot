"""GatchaRegisterStrategy command strategy."""
from ..domain import snowflake
from ..errors import InvalidCommand
from .gatcha_leaf_strategy import GatchaLeafStrategy


class GatchaRegisterStrategy(GatchaLeafStrategy):
    def arguments(self, context, source):
        super().arguments(context, source)
        data = context.message["data"]
        if data.get("options"):
            raise InvalidCommand("コマンド引数が不正です。")
        return {"message_id": snowflake(data.get("target_id"))}
