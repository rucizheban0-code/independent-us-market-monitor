# Loop Engineering Operating Contract

Status: research and data-quality workflow only. This contract does not authorize probability publication, trade execution, broker connectivity, or changes to existing ranking thresholds.

## Objective

Every monitoring cycle must produce an auditable state transition: inputs observed, analysis produced, independent checks completed, failures classified, and any repair proven by regression evidence. A task is not complete because an agent says it is complete.

## Required loop

1. **Ingest** — record source, provider event timestamp, local observation timestamp, symbol/universe scope, row counts, and fetch errors. Never substitute collection time for provider event time.
2. **Generate** — produce the snapshot or analysis as a candidate artifact. Preserve the prior known-good publication if the new candidate fails validation.
3. **Independently validate** — a separate read-only validator checks schema, freshness, duplicates, coverage, timestamp integrity, aggregation reconciliation, and publication-pointer consistency. The validator must not reuse the producer's success flag as proof.
4. **Gate** — publish only when the existing quality gates pass. On missing, stale, contradictory, or incomplete evidence, fail closed: withhold live rankings/probabilities and retain a clear diagnostic.
5. **Repair** — classify each failure with: symptom, impact, root-cause evidence, smallest safe change, regression test, rollback path, and owner/status. No speculative edits to production.
6. **Verify** — rerun the original failing case plus regression tests; compare before/after metrics; inspect the deployed artifact independently.
7. **Learn** — append a structured incident/repair record and convert recurring failure modes into deterministic tests or explicit operating rules.

## Separation of duties

- Producer code creates candidate data.
- Validator code independently checks the candidate and published result.
- Repair code must not be able to mark its own change as verified.
- A passing unit test is not proof of a successful production deployment; a deployment is not proof that live data is fresh.
- The validator should report its own version, run timestamp, input artifact timestamp, checks, evidence, and final PASS / WARN / FAIL state.

## Persistent state and audit record

For each cycle retain, at minimum:
- run_id, started_at, completed_at, code_revision;
- source/provider and per-source success/failure counts;
- universe_requested, received, fresh, stale, missing_timestamp counts;
- input_snapshot_id and output_artifact_id or content hash;
- checks performed and evidence references;
- failure class, repair reference, regression-test result;
- publish decision and reason.

Records must be append-only where storage supports it. If only a rolling latest-state file exists, label it as latest-state and do not claim historical accumulation.

## Stop conditions

Immediately stop publication for the affected scope when any of the following occurs:
- missing/invalid/future provider timestamps beyond the accepted tolerance;
- duplicate or malformed symbol rows that break reconciliation;
- quality-gate failure or unexplained coverage collapse;
- producer/validator disagreement;
- artifact timestamp or publication pointer mismatch;
- an untested repair or a regression failure.

Do not silently lower thresholds to make a run pass. Do not convert missing data into zero, infer a quote timestamp, or carry forward stale values as live.

## Change control

- Read current production files and tests before editing.
- Make the smallest isolated change on a separate branch.
- Add a regression test that fails before the repair and passes after it.
- Run the complete test suite and inspect workflow logs.
- Deploy only after checks pass; then independently fetch the published artifact and confirm the expected revision and data state.
- If any step is unverified, leave the task OPEN / VERIFYING and report the missing evidence.

## Non-negotiable project boundaries

- No broker API, credentials, order submission, or automated trading.
- No formal calibrated buy/sell probabilities until separately validated and explicitly authorized.
- Existing ranking, freshness, coverage, and publication thresholds are immutable unless the user explicitly approves a separately reviewed change.
- No paid data source, registration, or new paid infrastructure without explicit approval.

## Completion evidence template

```text
Task:
Files changed:
Baseline failure reproduced:
Regression test:
Full test suite:
Workflow run / job:
Published artifact independently checked:
Before -> after:
Remaining risks:
Status: OPEN | VERIFYING | VERIFIED
```
