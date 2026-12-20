# Offline result counterpart scope for frozen paper cohorts

- Isolated branch: `dots/nar-relay-evidence-20261219`, parent `fe021d445c264bc4e86d23151f41739a64bda108`.
- Unchanged read-only references: main `0139c30530cd9a9d8ef0696564aa4acbc523a44e`, PR #141 `6a70d60c36bacf158c9df1e299f99594a5e1d360`, PR #142 `2971a1b2fa2755414fe1113840346e45c27b90a0`.
- Scope: synthetic post-event reconciliation only. No generation of current/future predictions, race data fetch, actual orders, deposits, publication, strategy change, or third-party submission.

## Reproduction and fix

An old direct evaluation inner join ignored extra ranked starting positions of a known race: when the supplied results contained three ranked slots but the frozen ledger had only two, the two-row subset was incorrectly reported as a complete race. The ledger independently ignored the extra slot and subsequently reported all races reconciled even if part of the actual ranked roster was absent from the frozen evidence. Duplicate extra-slot rows could also be filtered before anyone checked that scope.

Direct evaluation and ledger now share a scope check for the presence of ranked slots outside the known roster, before duplicate rows are discarded. That known race contributes no new result rows or evaluation for that response, while a complete sibling is unaffected. The ledger obtains the known slots under its existing write transaction. Previously recorded partial evidence remains intact and a later complete in-scope response can reconcile it. Unrelated races and outside slots carrying only non-finish/cancellation markers do not disqualify a known race. Nothing can establish official authenticity from local shape alone. No ledger migration or rewrite of previously stored results is performed.

## Test evidence

In-memory Linux pandas and SQLite: 21 tests passed over the direct result (10), transaction atomicity (5), ledger (4), and reconciliation (2) suites. Four failures from the additions were reproduced against the unmodified product source (including an extra ranked slot, duplicated extra slot, falsely complete reconciliation, and an unintended partial write). The harness loaded the exact normalization, ledger, reconciliation and evaluator functions with their existing scoring helpers, using shared in-memory SQLite for the separate-connection rollback controls. All live feeds were deny-stubbed. This is not full application import/Windows/independent result verification.

Reproduce on a development checkout with the project's normal test dependencies, using only the synthetic test fixtures:
```
python -m pytest -q tests/test_shadow_result_completeness.py tests/test_dot_residual_shadow_atomicity.py tests/test_residual_shadow_ledger.py tests/test_shadow_reconciliation.py
```

Historical relay runs [50245116663](https://github.com/tanaka456jp/HorseRacingPredictions/actions/runs/50245116663) and [50245120973](https://github.com/tanaka456jp/HorseRacingPredictions/actions/runs/50245120973) do not establish activated dispatch or measurement, and the 2026-12-19 JST target branch `workflow_dispatch` query remains empty. Independent pre-off timestamp receipts and official final-result reconciliation remain **NOT_RUN**. Existing all-populated historical records do not acquire extra-slot evidence retroactively; inconsistent winner counts, authenticator/source binding, and complete historical replay are separate checks. Do not substitute synthetic controls for paper validation.

Model requested: internal GPT-6.2 Astra / Ultra. Actual backend and common-quota telemetry unverified. No Work/Codex delegation.
