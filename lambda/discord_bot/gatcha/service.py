"""Idempotent jobs, serialized draws and durable delivery states."""
from datetime import datetime, timezone
import logging
import time

from .domain import candidates, choose, source_url
from .errors import InvalidCommand, Retryable, TooLarge, UnknownDelivery
from .valueobjects.history_status import HistoryStatus
from .render import payload
from .subcommands import SUBCOMMANDS, text_channel
from .transport import DiscordError
from ..commands.history import is_gatcha_post

LOGGER = logging.getLogger("discord_bot.gatcha")


class Service:
    def __init__(self, repositories, discord, lookup, source_guild, guild_ids, profile_base, *, clock=time.time):
        self.repositories, self.discord, self.lookup = repositories, discord, lookup
        self.source_guild, self.guild_ids, self.profile_base = source_guild, guild_ids, profile_base
        self.clock = clock

    def process(self, job):
        try:
            self._process(job)
        finally:
            if job["action"] == {"command": "gatcha", "sub_command": "draw"}:
                record = self.repositories.gatcha_history.find_by_job(job)
                if record is not None:
                    values = {"status": record.status}
                    if record.lease_until is not None:
                        values["leaseUntil"] = record.lease_until
                    if record.result is not None:
                        values["result"] = record.result
                    self.repositories.slash_commands_history.update_pending(job, **values)

    def _process(self, job):
        now = int(self.clock())
        history = self.repositories.history_for(job)
        record = history.find_by_job(job)
        state = record.status if record is not None else None
        if state is not None and state.is_terminal:
            return
        if state == HistoryStatus.DELIVERED:
            self.repositories.gatcha_history.complete_delivery(job)
            return
        if state == HistoryStatus.SENDING:
            if record.lease_until is None:
                raise ValueError("Sending history must have a lease")
            if now <= record.lease_until:
                raise Retryable("delivery_in_progress")
            history.update(job, status=HistoryStatus.UNKNOWN, result="worker_interrupted_during_send")
            return
        if now > job["deadline"]:
            history.update(job, status=HistoryStatus.EXPIRED, result="deadline_exceeded")
            return
        record = history.claim(job, now)
        if record is None:
            current = history.find_by_job(job)
            state = current.status if current is not None else None
            if state is None or not state.is_terminal:
                raise Retryable("job_busy")
            return
        try:
            if is_gatcha_post(job):
                self.deliver(job)
            else:
                self.manage(job)
        except UnknownDelivery:
            history.update(job, status=HistoryStatus.UNKNOWN, result="discord_delivery_unknown")
            LOGGER.error("gatcha job=%s result=UNKNOWN", job["id"])
        except Retryable:
            current = history.find_by_job(job)
            if current is None or current.status != HistoryStatus.DELIVERED:
                history.update(job, status=HistoryStatus.RETRY)
            raise
        except (DiscordError, InvalidCommand) as error:
            # Only controlled text is returned; HTTP exception details are never echoed.
            text = str(error) if isinstance(error, InvalidCommand) else "Discordの権限・チャンネル設定を確認してください。"
            self.fail(job, text)
        except Exception:
            current = history.find_by_job(job)
            if current is not None and current.status == HistoryStatus.SENDING:
                history.update(job, status=HistoryStatus.UNKNOWN, result="storage_or_worker_failure_after_send_started")
                LOGGER.error("gatcha job=%s result=UNKNOWN", job["id"])
                return
            state = current.status if current is not None else None
            if state != HistoryStatus.DELIVERED and (state is None or not state.is_terminal):
                history.update(job, status=HistoryStatus.RETRY)
            raise

    def fail(self, job, text):
        self.repositories.history_for(job).update(job, status=HistoryStatus.FAILED, result="not_delivered")
        if job["action"]["sub_command"] != "auto":
            self.discord.reply(job, {"content": text, "allowed_mentions": {"parse": []}})

    def text_channel(self, channel_id, guild_id):
        return text_channel(self.discord, channel_id, guild_id)

    def manage(self, job):
        action = job["action"]["sub_command"]
        if job["action"]["command"] != "gatcha":
            raise InvalidCommand("未対応の操作です。")
        if job["guild_id"] != self.source_guild:
            raise InvalidCommand("管理操作はAITCサーバーで実行してください。")
        subcommand_type = SUBCOMMANDS.get(action)
        if subcommand_type is None:
            raise InvalidCommand("未対応の操作です。")
        subcommand = subcommand_type(self.repositories, self.discord, self.source_guild, self.guild_ids)
        text = subcommand.execute(job)
        self.discord.reply(job, {"content": text, "allowed_mentions": {"parse": []}})
        self.repositories.slash_commands_history.update(job, status=HistoryStatus.SUCCESS, result="completed")

    def timer_matches(self, job):
        timer = self.repositories.timers.find_by_guild(job["guild_id"])
        return (timer is not None and timer.active and timer.version == job["timer_version"]
                and timer.channel_id == job["channel_id"] and timer.source_guild_id == job["source_guild_id"])

    def deliver(self, job):
        mode = "AUTO" if job["action"]["sub_command"] == "auto" else "MANUAL"
        guild, job_id = job["guild_id"], job["id"]
        source_guild = job["source_guild_id"]
        history = self.repositories.gatcha_history
        if guild not in self.guild_ids:
            history.update(job, status=HistoryStatus.SKIPPED, result="guild_not_allowed")
            return
        if mode == "AUTO" and not self.timer_matches(job):
            history.update(job, status=HistoryStatus.SKIPPED, result="timer_changed")
            return
        self.repositories.delivery_locks.acquire(guild, source_guild, mode, job_id, int(self.clock()))
        try:
            channels = {c.channel_id for c in self.repositories.sources.list_active(source_guild)}
            works = [work for channel in sorted(channels)
                     for work in self.repositories.works.list_by_channel(source_guild, channel)]
            recent = [item.message_id for item in history.list_recent_successes(guild, source_guild, mode)
                      if item.message_id is not None]
            skipped = set()
            started = time.monotonic()
            while True:
                choices = candidates(works, channels, recent, skipped)
                if not choices:
                    self.fail(job, "現在配信できる登録作品がありません。")
                    return
                if time.monotonic() - started > 35:
                    raise Retryable("preparation_budget")
                work = choose(choices)
                try:
                    self.text_channel(work.channel_id, source_guild)
                    message = self.discord.message(work.channel_id, work.message_id)
                    if not message.get("content") and not message.get("attachments"):
                        skipped.add(work.message_id)
                        continue
                    author_member = self.discord.guild_member(source_guild, message["author"]["id"])
                    nickname = author_member.get("nick") if author_member is not None else None
                    files = self.discord.attachments(message, int(job.get("attachment_limit", 24 * 1024 * 1024)))
                    member_id = self.lookup.resolve(message["author"]["id"])
                    original_url = source_url(source_guild, work.channel_id, work.message_id)
                    outgoing = payload(message, files, self.profile_base, member_id,
                                       source_url=original_url, nickname=nickname)
                except DiscordError as error:
                    if error.status == 404 and error.code == 10008:
                        self.repositories.works.disable(source_guild, work.channel_id, work.message_id)
                        works = [registered for registered in works if registered != work]
                    elif error.status not in (403, 404):
                        raise
                    skipped.add(work.message_id)
                    continue
                except TooLarge:
                    skipped.add(work.message_id)
                    continue
                # Recheck changes made while attachments were being prepared.
                source = self.repositories.sources.find_by_id(source_guild, work.channel_id)
                current_work = self.repositories.works.find_by_id(source_guild, work.channel_id, work.message_id)
                if source is None or not source.active or current_work is None or not current_work.active:
                    skipped.add(work.message_id)
                    continue
                if mode == "AUTO" and not self.timer_matches(job):
                    history.update(job, status=HistoryStatus.SKIPPED, result="timer_changed")
                    return
                if int(self.clock()) > job["deadline"]:
                    history.update(job, status=HistoryStatus.EXPIRED)
                    return
                delivery = {"source_channel_id": work.channel_id, "message_id": work.message_id,
                            "source_url": original_url}
                # This durable boundary precedes every write that could publish a work.
                history.update(job, status=HistoryStatus.SENDING, **delivery)
                try:
                    sent = self.discord.post(job, outgoing, files) if mode == "AUTO" else self.discord.reply(job, outgoing, files)
                except TooLarge:
                    skipped.add(work.message_id)
                    history.update(job, status=HistoryStatus.RUNNING)
                    continue
                posted_at = self.clock()
                history.update(job, status=HistoryStatus.DELIVERED, posted_message_id=sent["id"],
                               posted_timestamp_ms=int(posted_at * 1000),
                               posted_at=datetime.fromtimestamp(posted_at, timezone.utc).isoformat())
                history.complete_delivery(job)
                return
        finally:
            self.repositories.delivery_locks.release(guild, source_guild, mode, job_id)
