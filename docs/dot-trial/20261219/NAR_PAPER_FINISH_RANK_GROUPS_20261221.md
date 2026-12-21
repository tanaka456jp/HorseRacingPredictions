# Offline paper finish-rank group integrity

- Dedicated branch `dots/nar-relay-evidence-20261219`; pinned parent `ad7687d2257210fd880a33cd8dafc4d81f4ebe2e`.
- Official main `a39a38400b529bc55ee1e8c2162e23639f49c969`, draft PR #141 `6a70d60c36bacf158c9df1e299f99594a5e1d360`, draft PR #142 `2971a1b2fa2755414fe1113840346e45c27b90a0` were read-only. Existing research jobs were inspected as metadata, not repeated or credited to this change.
- Work interval from 10:10:34 JST on 2026-12-21; isolated validation completed at 10:14:18 JST. A cloud reconnection occurred; elapsed time is not continuous active work.

## Problem and scope

In a complete four-runner field, `1,2,2,3` was counted as complete even though the two second-ranked horses occupy the second and third places. Likewise, a tie at rank four cannot fit two horses within a four-slot field (`1,2,4,4`). Both falsely complete cohorts could become immutable in SQLite. [JRA racing regulations, article 125](https://www.jra.go.jp/company/about/law/pdf/07.pdf) define rank from the count ahead; the [NAR public historical result table](https://sp.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode=3&k_raceDate=2026%2F07%2F19&k_raceNo=2) separately illustrates the valid `1,2,2,4` sequence. No named horse, odds, payout, or result dataset was used for any test.

The direct scorer and the persisted path share a structural check: groups of observed tied finishes cannot overlap or extend beyond the size of the frozen roster. Unknown results can still fill gaps; the new check is not a claim that a partial snapshot is complete. The writer checks the union of still-immutable recorded results and proposed new rows in the existing serialized transaction; duplicate replays do not count as more finishers and a conflicting immutable row still rolls back the transaction. Contradictory races do not add new ranked rows or become newly reconciled, while independent valid siblings can advance. Valid first-place ties remain stored but excluded from the single-winner score. Old impossible already-populated records are excluded from cumulative evaluation without any rewrite, history migration, automatic requeue, or inferred correction.

## Tested

- **32/32** selected synthetic tests with Python 3.12, pandas 2.2.3 and real in-memory SQLite 3.55.0: seven new test methods plus 25 existing completeness, atomicity, ledger and reconciliation tests. The new suite reproduced seven failures/subcases on the unchanged implementation, including false completion, contamination across partial batches, and scoring already-populated impossible ranks.
- **17,576** independent ordered-competition-rank oracle comparisons, including 2,583 valid and 14,993 impossible ranked multisets from fields of 1–8 slots, each rechecked in reverse. The oracle enumerated every full rank partition and every subset, separately from the implementation under test.
- Standard-checkout reproduction:
  ```sh
  python -m pytest -q tests/test_dot_shadow_finish_rank_groups.py tests/test_shadow_result_completeness.py tests/test_dot_residual_shadow_atomicity.py tests/test_residual_shadow_ledger.py tests/test_shadow_reconciliation.py
  ```
  The observed run used a unittest in-memory harness for exact selected source and scoring helpers (isolated in-memory SQLite, direct production fetcher hard-denied); the entire application's pytest run was **NOT_RUN** in this environment.

No new race-data fetch or forecast-service calls, forecasts, wagers, order/deposit services, strategy change, formal branch merge, or Actions/Runner dispatch. Windows, independently timestamped forecasts, official results reconciliation, profitability, and publication are **NOT_RUN** for this candidate. The check cannot authenticate rank/snapshot provenance, retrospectively recreate missing starters, or identify a wholly absent result source. Internal GPT-6.2 Astra / Ultra requested; actual backend model and shared-quota telemetry are unverified. No Work/Codex delegation.
