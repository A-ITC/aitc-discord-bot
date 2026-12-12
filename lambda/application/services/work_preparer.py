"""Prepare one selected work without managing jobs, leases or delivery states."""
from application.dto.prepared_work import PreparedWork
from ports.gatcha import WorkReader, MemberLookup

from domain.services.gatcha_rules import source_url
from domain.errors import ExternalOperationRejected, WorkUnavailable
from domain.services.command_validation import text_channel


class WorkPreparer:
    """選ばれた一つの作品を公開可能な内容へ変換する。
    元投稿・投稿者情報・添付・Webメンバー対応を取得し、1投稿分の表示を組み立てる。
    取得不能の理由を業務用の例外へ変換し、実行状態の管理は行わない。"""
    def __init__(self, reader: WorkReader, lookup: MemberLookup, profile_base: str, *, renderer, post_mapper):
        self.reader, self.lookup, self.profile_base = reader, lookup, profile_base
        self.renderer, self.post_mapper = renderer, post_mapper

    def prepare(self, work, source_guild, budget):
        try:
            return self._prepare(work, source_guild, budget)
        except ExternalOperationRejected as error:
            if getattr(error, "status", None) in (403, 404):
                raise WorkUnavailable(deleted=error.status == 404 and error.code == 10008) from None
            raise

    def _prepare(self, work, source_guild, budget):
        budget.check()
        text_channel(self.reader, work.channel_id, source_guild)
        message = self.reader.message(work.channel_id, work.message_id)
        if not message.get("content") and not message.get("attachments"):
            return None
        post = self.post_mapper(message)
        member = self.reader.guild_member(source_guild, post.author_id)
        nickname = member.get("nick") if member is not None else None
        files = self.reader.attachments(post)
        budget.check()
        member_id = self.lookup.resolve(post.author_id)
        budget.check()
        original_url = source_url(source_guild, work.channel_id, work.message_id)
        outgoing = self.renderer(post, self.profile_base, member_id,
                                 source_url=original_url, nickname=nickname, files=files)
        budget.check()
        return PreparedWork(work.channel_id, work.message_id, original_url, outgoing, files)
