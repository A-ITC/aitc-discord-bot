"""Validated queue contracts and token-free identities used by persistence."""
from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

from .valueobjects.command_action import CommandAction
from .valueobjects.schedule_slot import ScheduleSlot


class ReplyTarget(TypedDict):
    """Discordの初回応答と元メッセージ編集に必要な返信情報の型。
    Interaction ID・Application ID・短命なTokenだけをまとめる。
    永続化用の履歴情報から分離し、ログやDynamoDBには保存しない。"""
    id: str
    application_id: str
    token: str


def reply_target(job) -> ReplyTarget:
    return {"id": job["id"], "application_id": job["application_id"], "token": job["token"]}


class JobBase(TypedDict):
    """キューへ渡す各種ジョブに共通する識別情報と期限の型。
    実行先・登録元と、ミリ秒の生成時刻および秒単位の実行期限を持つ。
    操作別の引数や返信情報は、それぞれの派生型で宣言する。"""
    id: str
    guild_id: str
    channel_id: str
    source_guild_id: str
    timestamp: int
    created_at: int
    deadline: int


class DrawAction(TypedDict):
    """手動抽選を識別する操作名の型。
    commandをgatcha、sub_commandをdrawに固定する。
    キューの操作種別を型で区別するために使用する。"""
    command: Literal["gatcha"]
    sub_command: Literal["draw"]


class AutoAction(TypedDict):
    """定時投稿を識別する操作名の型。
    commandをgatcha、sub_commandをautoに固定する。
    手動抽選と異なり、返信Tokenを必要としない処理を識別する。"""
    command: Literal["gatcha"]
    sub_command: Literal["auto"]


class ManagementAction(TypedDict):
    """作品・登録元・タイマーの管理操作を識別する型。
    許可した管理サブコマンド名をリテラルとして列挙する。
    操作名はキューと内部処理で共通のスペース区切り表記を使う。"""
    command: Literal["gatcha"]
    sub_command: Literal["channel add", "channel remove", "register", "remove", "timer config", "timer remove"]


class ManualDrawJob(JobBase):
    """利用者が実行した手動抽選ジョブの型。
    共通の識別情報に、公開抽選の操作名と返信情報を加える。
    任意の添付上限を持ち、decode_jobで実行前に入力を検証する。"""
    action: DrawAction
    token: str
    application_id: str
    attachment_limit: NotRequired[int]


class AutoPostJob(JobBase):
    """Schedulerが生成する自動投稿ジョブの型。
    投稿先と期限に加え、タイマー設定の世代を保持する。
    返信Tokenを持たず、設定変更後の古い投稿を世代の照合で防ぐ。"""
    action: AutoAction
    timer_version: str


class ManagementArgs(TypedDict, total=False):
    """管理操作ごとに必要となる引数を表す型。
    対象ギルド・チャンネル・メッセージ・投稿枠を宣言する。
    各操作で必要なキーの組み合わせはdecode_jobで検証する。"""
    guild: str
    channel: str
    message_id: str
    slots: list[dict[str, int]]


class ManagementJob(JobBase):
    """登録元・作品・タイマーを変更する管理ジョブの型。
    管理操作の識別子、操作別の引数、実行者への返信情報を保持する。
    入力変換で権限を確認し、実行前にもジョブ形式を検証する。"""
    action: ManagementAction
    token: str
    application_id: str
    args: ManagementArgs


type Job = ManualDrawJob | AutoPostJob | ManagementJob

MANAGEMENT_ACTIONS = frozenset(("channel add", "channel remove", "register", "remove", "timer config", "timer remove"))


def is_posting(job) -> bool:
    return job["action"]["command"] == "gatcha" and job["action"]["sub_command"] in ("draw", "auto")


def decode_job(value: object) -> Job:
    """Validate once at the SQS boundary; keep the existing wire format."""
    if not isinstance(value, dict):
        raise ValueError("Expected a job object")
    for name in ("id", "guild_id", "channel_id", "source_guild_id"):
        if not isinstance(value.get(name), str) or not value[name]:
            raise ValueError(f"Missing job {name}")
    for name in ("timestamp", "created_at", "deadline"):
        if type(value.get(name)) is not int or value[name] < 0:
            raise ValueError(f"Invalid job {name}")
    if value["deadline"] < value["created_at"]:
        raise ValueError("Job deadline precedes its creation")
    action = value.get("action")
    if not isinstance(action, dict) or set(action) != {"command", "sub_command"} or action["command"] != "gatcha":
        raise ValueError("Invalid job action")
    operation = action["sub_command"]
    if not isinstance(operation, str) or operation not in MANAGEMENT_ACTIONS | {"draw", "auto"}:
        raise ValueError("Unsupported job action")
    if operation == "auto":
        if not isinstance(value.get("timer_version"), str) or not value["timer_version"]:
            raise ValueError("Missing timer generation")
        if "token" in value or "application_id" in value:
            raise ValueError("Automatic jobs cannot contain reply credentials")
    else:
        from .domain import interaction_token, snowflake
        interaction_token(value.get("token"))
        snowflake(value.get("application_id"))
    if "attachment_limit" in value and (type(value["attachment_limit"]) is not int or value["attachment_limit"] <= 0):
        raise ValueError("Invalid attachment limit")
    args = value.get("args", {})
    if not isinstance(args, dict):
        raise ValueError("Invalid management arguments")
    required = {"register": {"message_id"}, "remove": {"message_id"}, "timer config": {"guild", "channel", "slots"},
                "timer remove": {"guild"}}.get(operation, set())
    if set(args) != required:
        raise ValueError("Unexpected management arguments")
    for name in required - {"slots"}:
        if not isinstance(args[name], str) or not args[name]:
            raise ValueError(f"Invalid argument {name}")
    if "slots" in required:
        if not isinstance(args["slots"], list) or len(args["slots"]) != 1:
            raise ValueError("Expected one timer slot")
        for slot in args["slots"]:
            if not isinstance(slot, dict) or set(slot) != {"day", "hour"}:
                raise ValueError("Invalid timer slot")
            ScheduleSlot(**slot)
    return value


@dataclass(frozen=True, slots=True)
class HistoryIdentity:
    """履歴の識別と保存に必要な情報だけを保持する不変の値。
    ジョブID・生成時刻・操作・対象情報をキューのデータから取り出す。
    返信TokenとApplication IDを含めず、実行処理と保存処理を分離する。"""
    job_id: str
    timestamp_ms: int
    guild_id: str
    channel_id: str
    action: CommandAction
    source_guild_id: str | None = None
    target_guild_id: str | None = None
    target_channel_id: str | None = None
    target_message_id: str | None = None
    target_slots: tuple[ScheduleSlot, ...] = ()

    @property
    def is_posting(self) -> bool:
        return self.action.command == "gatcha" and self.action.sub_command in ("draw", "auto")

    @property
    def mode(self) -> Literal["MANUAL", "AUTO"]:
        return "AUTO" if self.action.sub_command == "auto" else "MANUAL"

    @classmethod
    def from_job(cls, job):
        if isinstance(job, cls):
            return job
        action = job["action"]
        if (not isinstance(action, dict) or set(action) != {"command", "sub_command"}
                or not isinstance(action["command"], str) or not action["command"]
                or not isinstance(action["sub_command"], str)):
            raise ValueError("Expected a command/sub_command action map")
        args = job.get("args", {})
        return cls(job_id=job["id"], timestamp_ms=int(job["timestamp"]), guild_id=job["guild_id"],
                   channel_id=job["channel_id"], action=CommandAction(**action),
                   source_guild_id=job.get("source_guild_id"), target_guild_id=args.get("guild"),
                   target_channel_id=args.get("channel"), target_message_id=args.get("message_id"),
                   target_slots=tuple(ScheduleSlot(**slot) for slot in args.get("slots", [])))
