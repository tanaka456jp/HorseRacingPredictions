# NAR paper shadow: reject finish ranks beyond the frozen field

Fixed parent `1d7bd13e14b563cf34e68ca3e384ea951ecd3747`; main `0139c30530cd9a9d8ef0696564aa4acbc523a44e`. PR #141 and #142 unchanged. Scope is evaluation-data integrity with synthetic records only, not actual racing prediction or operation.

Positive integral ranks were accepted without a field-size bound: a two-horse frozen race with ranks `1,99` could count as fully evaluated and could become immutable in the shadow ledger. An impossible rank may also appear in a duplicated observation, so perform the check **before** deduplicating ranked rows.

Both direct evaluation and persisted reconciliation share the existing ranked-slot validator. A race with any rank exceeding the number of distinct frozen slots contributes no new rows or evaluation from that response; sibling races and prior partial rows are unchanged. Count slots, not their maximum post-position number, so a sparse two-slot roster still has a maximum rank of two. Existing positive-integer validation, non-finish handling, transaction/immutability checks, and dead-heat policy remain. Competition-rank continuity, actual official completeness, the authenticity of timestamps/results, and corrections to legacy already-persisted results are separate. A legacy fully populated ledger is not rewritten or requeued; cumulative evaluation excludes evidence rejected by the current reader.

## Evidence

- Linux in-memory pandas 2.2.3 / SQLite 3.55.0: **25/25** tests across direct completeness, atomicity, ledger, and reconciliation. The added tests gave **7** old failing cases/subcases on the unchanged implementation, including impossible Int64 rank, sparse slots, reversed duplicates, and a ledger result that became immutable prematurely. The classic atomic rollback test now uses a conflicting rank that is *itself* within the field, keeping its original purpose.
- Exact product helpers and SQLite operations executed; scoring helpers were loaded from fixed source, test I/O replaced with isolated in-memory SQLite and the real fetcher was denied. No packages installed, no Jobs/Actions/Runner were launched, no official external race data, results, predictions, wagers, orders, funds or publication accessed. Windows, independent pre-off attestation, live result reconciliation and product release are **NOT_RUN**.
- Fixed candidate blobs:
  - `src/horse_racing_predictions/shadow_result_slots.py`: `e703585db3e68befe4538cf703d0edbb59e0ad5c`
  - `tests/test_shadow_result_completeness.py`: `4c8d31134ff54848d565ff7ff4e29c9e85ab1cc2`
  - `tests/test_dot_residual_shadow_atomicity.py`: `e5ce9cdbfefe641426a898740cd0d2803f8c2456`
- Reproduce with the existing Python development dependencies against synthetic tests:
  `python -m pytest -q tests/test_shadow_result_completeness.py tests/test_dot_residual_shadow_atomicity.py tests/test_residual_shadow_ledger.py tests/test_shadow_reconciliation.py`
- Observed start 01:21:13 JST. Model requested internal GPT-6.2 Astra / Ultra; independent backend/quota telemetry unavailable, no outside delegation.

Next: if needed, add a read-only classification for already-populated legacy results held by this guard. It must not reopen or replace official evidence by inference from a synthetic fixture.
