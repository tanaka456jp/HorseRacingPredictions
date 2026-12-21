from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path

import pandas as pd

from .residual_v12_shadow import evaluate_shadow_results
from .shadow_result_slots import (
    _normalized_slot_values,
    _paper_rank_groups_possible,
    _paper_result_integer,
    _validated_ranked_slots,
)


_PAPER_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ](?:[01][0-9]|2[0-3]):[0-5][0-9]"
    r"(?::[0-5][0-9](?:\.[0-9]{1,9})?)?(?:Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])\Z"
)


def _explicit_paper_timestamp(value):
    if isinstance(value, str):
        value = value.strip()
        if (not _PAPER_TIMESTAMP.fullmatch(value)
                or value.endswith(("-00:00", "-0000"))):
            raise ValueError("full date and offset required")
    elif not isinstance(value, datetime):
        raise ValueError("dated timestamp required")
    return pd.Timestamp(value)


def _paper_prediction_times(observed, scheduled) -> tuple[str, str]:
    """Reject missing/naive or late timestamps at the ledger boundary.

    This proves consistency of supplied timestamps, not independent time
    attestation. Do not guess a zone or silently shift an existing timestamp.
    """
    try:
        before, post = _explicit_paper_timestamp(observed), _explicit_paper_timestamp(scheduled)
        if any(pd.isna(t) or t.tzinfo is None or t.utcoffset() is None
               for t in (before, post)):
            raise ValueError("offset required")
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("paper shadow timestamps require a valid explicit offset") from exc
    if before >= post:
        raise ValueError("paper shadow prediction must precede scheduled post")
    return before.isoformat(), post.isoformat()


class ResidualShadowLedger:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS shadow_rows (
                race_id TEXT NOT NULL,
                horse_id TEXT NOT NULL,
                post_position INTEGER NOT NULL,
                race_date TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                scheduled_post_time TEXT NOT NULL,
                decimal_odds REAL NOT NULL,
                market_probability REAL NOT NULL,
                residual_v12_probability REAL NOT NULL,
                overlay_ratio REAL NOT NULL,
                fixed_gamma REAL NOT NULL,
                finish_position INTEGER,
                PRIMARY KEY (race_id, horse_id)
            )
        """)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def record_predictions(self, predictions: pd.DataFrame) -> int:
        required = {
            "race_id",
            "horse_id",
            "post_position",
            "race_date",
            "observed_at",
            "scheduled_post_time",
            "decimal_odds",
            "market_probability",
            "residual_v12_probability",
            "overlay_ratio",
            "fixed_gamma",
        }
        missing = required - set(predictions.columns)
        if missing:
            raise ValueError(
                f"shadow ledger predictions missing columns: {sorted(missing)}"
            )

        inserted = 0
        with self.conn:
            # Serialize the identity lookup, result cutoff and insert without
            # migrating old ledgers or changing existing result rows.
            self.conn.execute("BEGIN IMMEDIATE")
            result_seen: dict[str, bool] = {}
            for row in predictions.itertuples(index=False):
                observed, post = _paper_prediction_times(row.observed_at, row.scheduled_post_time)
                values = (
                    str(row.race_id),
                    str(row.horse_id),
                    _paper_result_integer(row.post_position, "post_position"),
                    str(pd.Timestamp(row.race_date).date()),
                    observed,
                    post,
                    float(row.decimal_odds),
                    float(row.market_probability),
                    float(row.residual_v12_probability),
                    float(row.overlay_ratio),
                    float(row.fixed_gamma),
                )
                slot = self.conn.execute(
                    "SELECT horse_id FROM shadow_rows WHERE race_id=? AND post_position=?",
                    (values[0], values[2]),
                ).fetchall()
                if any(horse_id != values[1] for (horse_id,) in slot):
                    raise ValueError("ambiguous horse identity for shadow race/post")
                existing = self.conn.execute(
                    """
                    SELECT post_position,race_date,observed_at,scheduled_post_time,
                           decimal_odds,market_probability,residual_v12_probability,
                           overlay_ratio,fixed_gamma
                    FROM shadow_rows
                    WHERE race_id=? AND horse_id=?
                    """,
                    values[:2],
                ).fetchone()
                if existing is not None:
                    comparable = (
                        values[2],
                        values[3],
                        values[4],
                        values[5],
                        values[6],
                        values[7],
                        values[8],
                        values[9],
                        values[10],
                    )
                    if tuple(existing) != comparable:
                        raise ValueError(
                            "immutable shadow prediction conflict for "
                            f"{values[0]} / {values[1]}"
                        )
                    continue

                # A late row's own timestamp cannot prove it was recorded
                # before this ledger already observed a ranked result. Keep
                # the original race roster, even if just one slot settled.
                race_id = values[0]
                if race_id not in result_seen:
                    result_seen[race_id] = self.conn.execute(
                        """
                        SELECT 1 FROM shadow_rows
                        WHERE race_id=? AND finish_position IS NOT NULL
                        LIMIT 1
                        """,
                        (race_id,),
                    ).fetchone() is not None
                if result_seen[race_id]:
                    raise ValueError("cannot extend shadow race roster after recorded results")

                self.conn.execute(
                    """
                    INSERT INTO shadow_rows (
                        race_id,horse_id,post_position,race_date,observed_at,
                        scheduled_post_time,decimal_odds,market_probability,
                        residual_v12_probability,overlay_ratio,fixed_gamma
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    values,
                )
                inserted += 1
        return inserted

    def record_results(self, results: pd.DataFrame) -> int:
        if results.empty:
            return 0
        required = {"race_id", "post_position", "finish_position"}
        missing = required - set(results.columns)
        if missing:
            raise ValueError(
                f"shadow ledger results missing columns: {sorted(missing)}"
            )

        # Normalize original cells before SQLite opens a write transaction.
        frame = _normalized_slot_values(results)

        updated = 0
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")

            frozen_results: dict[str, dict[int, list[int | None]]] = {}

            def known_positions(race_id):
                rows = self.conn.execute(
                    "SELECT post_position, finish_position FROM shadow_rows WHERE race_id=?",
                    (race_id,),
                ).fetchall()
                fields = frozen_results[race_id] = {}
                for position, finish in rows:
                    fields.setdefault(position, []).append(finish)
                return set(fields) if fields else None

            ranked = _validated_ranked_slots(frame, known_positions)
            for race_id, group in ranked.groupby("race_id", sort=False):
                fields = frozen_results[race_id]
                proposed: dict[int, int] = {}
                for row in group.itertuples(index=False):
                    position, rank = int(row.post_position), int(row.finish_position)
                    current = fields[position]
                    if len(current) != 1:
                        raise ValueError("ambiguous horse identity for shadow race/post")
                    existing_finish = current[0]
                    if existing_finish is not None:
                        if int(existing_finish) != rank:
                            raise ValueError(
                                "immutable shadow result conflict for "
                                f"{race_id} post {position}"
                            )
                        continue
                    proposed[position] = rank

                # Repeated observations of the same stored horse do not add
                # another finisher. Check the union before writing this race.
                if any(len(values) != 1 for values in fields.values()):
                    continue
                prior_ranks = [values[0] for values in fields.values() if values[0] is not None]
                if not _paper_rank_groups_possible(
                    [*prior_ranks, *proposed.values()], len(fields),
                ):
                    continue
                for position, rank in proposed.items():
                    self.conn.execute(
                        """
                        UPDATE shadow_rows
                        SET finish_position=?
                        WHERE race_id=? AND post_position=?
                        """,
                        (rank, race_id, position),
                    )
                    updated += 1
        return updated

    def pending_race_ids(self) -> list[str]:
        rows = self.conn.execute(
            """
            SELECT race_id
            FROM shadow_rows
            GROUP BY race_id
            HAVING SUM(
                CASE WHEN finish_position IS NULL THEN 1 ELSE 0 END
            ) > 0
            ORDER BY race_id
            """
        ).fetchall()
        return [str(row[0]) for row in rows]

    def cumulative_frame(self) -> pd.DataFrame:
        return pd.read_sql_query(
            """
            SELECT race_id,horse_id,post_position,race_date,observed_at,
                   scheduled_post_time,decimal_odds,market_probability,
                   residual_v12_probability,overlay_ratio,fixed_gamma,
                   finish_position
            FROM shadow_rows
            ORDER BY race_date,race_id,post_position
            """,
            self.conn,
        )

    def cumulative_summary(self) -> dict:
        frame = self.cumulative_frame()
        if frame.empty:
            return {
                "status": "empty",
                "prediction_rows": 0,
                "prediction_races": 0,
                "evaluated_rows": 0,
                "evaluated_races": 0,
            }

        predictions = frame.drop(
            columns=["finish_position"]
        ).copy()
        results = frame.loc[
            frame["finish_position"].notna(),
            ["race_id", "post_position", "finish_position"],
        ].copy()
        evaluation = evaluate_shadow_results(
            predictions,
            results,
        )
        overlay = pd.to_numeric(
            frame["overlay_ratio"],
            errors="raise",
        )
        return {
            "status": evaluation["status"],
            "prediction_rows": int(len(frame)),
            "prediction_races": int(frame["race_id"].nunique()),
            "evaluated_rows": int(
                evaluation.get("evaluated_rows", 0)
            ),
            "evaluated_races": int(
                evaluation.get("evaluated_races", 0)
            ),
            "positive_overlay_rows": int(overlay.gt(0.0).sum()),
            "overlay_ge_5pct_rows": int(overlay.ge(0.05).sum()),
            "overlay_ge_10pct_rows": int(overlay.ge(0.10).sum()),
            "evaluation": evaluation,
        }
