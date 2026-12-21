"""Strict placement and unique-slot handling for offline shadow-result evidence."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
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


def _normalized_slot_values(results: pd.DataFrame) -> pd.DataFrame:
    frame = results[["race_id", "post_position", "finish_position"]].copy()
    positions = [_paper_result_integer(v, "post_position") for v in frame["post_position"]]
    finishes = [_paper_result_integer(v, "finish_position", missing_allowed=True)
                for v in frame["finish_position"]]
    frame["race_id"] = frame["race_id"].astype(str)
    frame["post_position"] = positions
    frame["finish_position"] = pd.array(finishes, dtype="Int64")
    return frame


def _validated_ranked_slots(frame: pd.DataFrame, known_positions) -> pd.DataFrame:
    """Keep a known race pending when ranked evidence contradicts its frozen field."""
    excluded_races = set()
    for race_id, group in frame.groupby("race_id", sort=False):
        positions = known_positions(race_id)
        ranked = group.loc[group["finish_position"].notna()]
        if (positions is None
                or not set(ranked["post_position"]).issubset(positions)
                or ranked["finish_position"].gt(len(positions)).any()):
            excluded_races.add(race_id)
    frame = frame.loc[~frame["race_id"].isin(excluded_races)]
    # Check all ranked observations first: a duplicate extra slot cannot
    # disappear during deduplication and then allow premature reconciliation.
    # An impossible finish rank must likewise be detected before deduplication.
    return frame.drop_duplicates(
        ["race_id", "post_position"], keep=False
    ).dropna(subset=["finish_position"])


def _paper_rank_groups_possible(ranks: Iterable[int], field_size: int) -> bool:
    """An observed tie occupies consecutive places before the next higher rank.

    Missing finishes can leave gaps; do not assume where they belong. The
    last observed group still must fit within the frozen field.
    """
    counts: Counter[int] = Counter()
    for rank in ranks:
        if type(rank) is not int or rank < 1:
            return False
        counts[rank] += 1
    earlier_group_end = 0
    for rank, count in sorted(counts.items()):
        if rank <= earlier_group_end:
            return False
        earlier_group_end = rank + count - 1
        if earlier_group_end > field_size:
            return False
    return True


def normalize_shadow_result_slots(results: pd.DataFrame, known_positions) -> pd.DataFrame:
    """Keep only scoped ranks that could describe the frozen field."""
    ranked = _validated_ranked_slots(_normalized_slot_values(results), known_positions)
    excluded_races = set()
    for race_id, group in ranked.groupby("race_id", sort=False):
        field_size = len(known_positions(race_id))
        if not _paper_rank_groups_possible(
            (int(rank) for rank in group["finish_position"]), field_size,
        ):
            excluded_races.add(race_id)
    return ranked.loc[~ranked["race_id"].isin(excluded_races)]
