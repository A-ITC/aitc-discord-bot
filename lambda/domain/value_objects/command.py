"""コマンドの実行に必要な入力と検証済みの引数を定義する。"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Command:
    """実行するコマンドの名前と引数を表す。

    名前は空白区切りの階層を含み、引数は選択されたStrategyが検証する。"""

    name: str
    options: Mapping[str, Any] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class CommandActor:
    """コマンドを実行したDiscordユーザーを識別する。"""

    user_id: str
    username: str


@dataclass(frozen=True, slots=True)
class CommandContext:
    """各Strategyが引数の検証と実行に使うジョブの情報を保持する。"""

    job_id: str
    guild_id: str
    channel_id: str
    # Interactionの生成時刻はミリ秒、受付時刻と実行期限は秒で保持する。
    timestamp: int
    created_at: int
    deadline: int
    # 管理権限の判定に使う実行者のロールID。
    roles: tuple[str, ...] = ()
    # 作品の登録・解除はメッセージメニューからの実行に限る。
    message_menu: bool = False
    # Scheduler以外の入口では、実行者の権限を検証する。
    scheduled: bool = False
    actor: CommandActor | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class CommandArguments:
    """Strategyが検証した引数と、ガチャで使用する登録元ギルドIDを保持する。

    実行時にStrategyへ渡し、履歴に記録する操作対象の抽出にも使う。"""

    values: Mapping[str, Any] = field(default_factory=dict)
    source_guild_id: str | None = None
