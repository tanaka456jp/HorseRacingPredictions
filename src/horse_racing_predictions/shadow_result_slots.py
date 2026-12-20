"""Strict placement and unique-slot handling for offline shadow-result evidence."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

import pandas as pd


_POSITION_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
_NONFINITE = {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}


def _paper_result_integer(value, field: str, *, missing_allowed: bool = False) -> int | None:
    """Require positive integral positions; non-numeric finish labels remain unsettled."""
    if not pd.api.types.is_bool(value):
        text = str(value).strip()
        try:
            number = Decimal(text) if _POSITION_NUMBER.fullmatch(text) or text.lower() in _NONFINITE else None
        except InvalidOperation:
            number = None
        if number is None or number.is_nan():
            if missing_allowed:
                return None
        elif number.is_finite() and number == number.to_integral_value() and 0 < number < 2**63:
            return int(number)
    raise ValueError(f"invalid integral shadow result field: {field}")


def normalize_shadow_result_slots(results: pd.DataFrame) -> pd.DataFrame:
    """Keep only results with an unambiguous slot and a positive integral rank.

    An unsettled duplicate conflicts with a ranked observation. Exclude such
    slots before removing missing ranks, without rounding any original cell.
    The caller handles whether the remaining races are complete.
    """
    frame = results[["race_id", "post_position", "finish_position"]].copy()
    positions = [_paper_result_integer(v, "post_position") for v in frame["post_position"]]
    finishes = [_paper_result_integer(v, "finish_position", missing_allowed=True)
                for v in frame["finish_position"]]
    frame["race_id"] = frame["race_id"].astype(str)
    frame["post_position"] = positions
    frame["finish_position"] = pd.array(finishes, dtype="Int64")
    return frame.drop_duplicates(
        ["race_id", "post_position"], keep=False
    ).dropna(subset=["finish_position"])
