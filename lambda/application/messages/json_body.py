"""HTTPとSQSで共通の厳密なJSON解析を提供する。"""

import json
from collections.abc import Iterable


def unique_object(pairs: Iterable[tuple[str, object]]) -> dict:
    """キーの重複を拒否して辞書を作る。"""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def reject_constant(_: str):
    """NaNやInfinityなどの非有限値を拒否する。"""
    raise ValueError("invalid_json_constant")


def load_body(body: str | bytes) -> object:
    """重複キーと非有限値を拒否してJSON本文を復元する。"""
    return json.loads(
        body, object_pairs_hook=unique_object, parse_constant=reject_constant
    )
