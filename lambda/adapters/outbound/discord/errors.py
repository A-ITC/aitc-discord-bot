"""REST層で扱うDiscord固有のエラー。Port境界で意味のある例外へ変換する。"""

from domain.errors import Retryable, UnknownDelivery, TooLarge, WorkUnavailable


# Only reasons created by the transport/time budget may survive this boundary.
_SAFE_REASONS = frozenset(
    (
        "response_too_large",
        "write_budget_exceeded",
        "discord_transport",
        "read_transport",
        "invalid_write_response",
        "invalid_read_response",
        "discord_rate_limit",
        "discord_write_5xx",
        "discord_read_5xx",
        "request_limit",
        "discord_upload_limit",
        "untrusted_attachment_url",
        "attachment_limit",
        "attachment_unavailable",
        "preparation_budget",
        "invalid_bot_token",
    )
)


class DiscordError(Exception):
    """Discord APIが返したHTTPステータスとエラーコードを表す。"""

    def __init__(self, status: int, code: int | None = None) -> None:
        """HTTPステータスとDiscordのエラーコードを保持する。"""
        self.status, self.code = status, code
        super().__init__(f"discord_http_{status}")


def safe_discord_error(
    error: BaseException, _seen: dict[int, BaseException] | None = None
) -> BaseException:
    """Copy failure semantics and traceback, excluding provider text and credentials.

    The safe copy is also rethrown so callers and the Lambda runtime cannot log
    the original message, notes or exception chain later.
    """
    seen = {} if _seen is None else _seen
    if id(error) in seen:
        return seen[id(error)]
    reason = (
        error.args[0]
        if len(error.args) == 1 and isinstance(error.args[0], str)
        else None
    )
    if isinstance(error, UnknownDelivery):
        safe = UnknownDelivery(
            reason if reason in _SAFE_REASONS else "discord_delivery_unknown"
        )
    elif isinstance(error, Retryable):
        safe = Retryable(
            reason if reason in _SAFE_REASONS else "discord_request_retryable",
            retry_after=error.retry_after,
        )
    elif isinstance(error, TooLarge):
        safe = TooLarge(
            reason if reason in _SAFE_REASONS else "discord_request_too_large"
        )
    elif isinstance(error, DiscordError):
        safe = DiscordError(
            error.status if type(error.status) is int else 0,
            error.code if type(error.code) is int else None,
        )
    elif isinstance(error, WorkUnavailable):
        safe = WorkUnavailable(deleted=error.deleted, reason=error.reason)
    elif isinstance(error, TypeError):
        safe = TypeError("discord_request_type_error")
    elif isinstance(error, ValueError):
        safe = ValueError(
            reason if reason in _SAFE_REASONS else "discord_request_value_error"
        )
    else:
        safe = RuntimeError(f"discord_request_failed ({type(error).__name__})")
    seen[id(error)] = safe
    safe = safe.with_traceback(error.__traceback__)
    cause = error.__cause__
    if cause is None and not error.__suppress_context__:
        cause = error.__context__
    if cause is not None:
        safe.__cause__ = safe_discord_error(cause, seen)
    safe.__suppress_context__ = True
    return safe
