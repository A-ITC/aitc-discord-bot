"""Prepare one selected work without managing jobs, leases or delivery states."""
from application.dto.prepared_work import PreparedWork
from ports.gatcha import WorkReader, MemberLookup

from domain.services.gatcha_rules import source_url
from domain.services.command_validation import text_channel
from ports.identifier_validator import IdentifierValidator


class WorkPreparer:
    """選ばれた一つの作品を公開可能な内容へ変換する。
    元投稿・投稿者情報・添付・Webメンバー対応を取得し、1投稿分の表示を組み立てる。
    取得済みの情報はPortの型で受け取り、実行状態の管理は行わない。"""
    def __init__(self, reader: WorkReader, lookup: MemberLookup, profile_base: str, *, renderer,
                 identifiers: IdentifierValidator):
        self.reader, self.lookup, self.profile_base = reader, lookup, profile_base
        self.renderer = renderer
        self.identifiers = identifiers

    def prepare(self, work, source_guild, budget):
        budget.check()
        text_channel(self.reader, work.channel_id, source_guild)
        message = self.reader.message(work.channel_id, work.message_id)
        post = message.post
        if post is None or not message.has_content:
            return None
        member = self.reader.guild_member(source_guild, post.author_id)
        nickname = member.nickname if member is not None else None
        files = self.reader.attachments(post)
        budget.check()
        member_id = self.lookup.resolve(post.author_id)
        budget.check()
        original_url = source_url(source_guild, work.channel_id, work.message_id, self.identifiers)
        outgoing = self.renderer(post, self.profile_base, member_id,
                                 source_url=original_url, nickname=nickname, files=files)
        budget.check()
        return PreparedWork(work.channel_id, work.message_id, original_url, outgoing, files)
