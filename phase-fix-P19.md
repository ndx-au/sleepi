# Phase Fix Ledger — P19

- **Phase:** `P19` — Freeze the Python contract
- **Pass:** 1
- **Reviewed UTC:** 2026-12-15T09:55:00Z
- **Reviewed revision:** `275f48f24ed6c9676854da525dd1668660a07a8c` (`main`, implementation `f79dae9e7f261800670332f9faf60fb5a7242c79`)
- **Verdict:** `NEEDS_FIXES`
- **Summary:** 1 open · 0 verified fixed · 0 regressed

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `P19-S01` | `#105` | OPEN (reopened) | `f79dae9` / `275f48f` | FAIL | Rust crate (`Cargo.toml`, `rust/src/`) builds & passes `cargo test`; contract inventory has `F01` in `docs/contracts/python-contract-2bf28fc.md:47,136`. |
| `P19-S02` | `#106` | CLOSED (`completed`) | `f79dae9` / `275f48f` | PASS | Double Python replay, normalizer allowlist, 4 fault-injection controls, and cold/warm baseline provenance verified. |
| `P19-S03` | `#107` | OPEN | `275f48f` | FAIL | Blocked by `F01` on `P19-S01`. |

## Open findings

- [ ] **F01** (`Major`) — **Slice:** `P19-S01` (`#105`) · **Ref:** `docs/contracts/python-contract-2bf28fc.md:47,136`
  - **First seen:** Pass `1` (`275f48f`) · **Last checked:** Pass `1` (`275f48f`)
  - **Defect:** The frozen Python contract inventory documents `--check` `decision` and `decide_shutdown` outcomes as `"sleep" | "stay_awake" | "unknown"` (lines 47 and 136), which does not match `2bf28fc`.
  - **Reproduce:** `git show 2bf28fc:src/sleepi/policy.py | sed -n '18,65p'` and `git show 2bf28fc:src/sleepi/cli.py | sed -n '215,245p'` (and observe `"decision": "defer"` in `tests.p19_diff` `--check` output).
  - **Expected vs observed:** `ShutdownDecision.outcome` in `src/sleepi/policy.py:20` is `Literal["defer", "conditional", "eligible"]`, emitted directly by `cli.py:229`. Unknown/missing signals (`remaining is None` or `veto_active is None`) yield `"conditional"`, while failed/active/below-threshold idle, remaining `min_awake_seconds`, active request veto, or changed HTTP activity yield `"defer"`, and all-met conditions yield `"eligible"`.
  - **Required to close:** Update `docs/contracts/python-contract-2bf28fc.md` lines 47 and 136 to accurately reflect `"defer" | "conditional" | "eligible"` and `decide_shutdown` semantics at `2bf28fc`, then re-run `ndx-verify-phase P19` (Pass 2).

## Verified fixed (awaiting full phase clearance)

_None yet._

## Exit gate & known-bad control log (Pass 1)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| Rust crate & toolchain | `cargo check --all-targets`, `cargo test`, `cargo run` (`rustc 1.97.1` / `cargo 1.97.1`) | `cargo run` scaffolding binary | Expected exit `1` scaffolding notice; observed exit `1` with `sleepi native runtime scaffolding (0.1.0); Python remains the active runtime during M9.` | PASS |
| Double replay & 4 fault controls | `.venv/bin/python -m unittest tests.test_p19_diff -v` (`Ran 1 test in 4.176s — OK`) | `changed_exit_code`, `dropped_body_byte`, `premature_stop`, `duplicate_wake` | Expected `DifferentialMismatchError` naming diverging field; all 4 raised `DifferentialMismatchError` on `exit_code`, `stream`, `lifecycle_actions`, `lifecycle_actions` | PASS |
| Unnormalized divergence control | `NORMALIZATION_RULES` allowlist audit (`tests/p19_diff.py:32-38`) | Injected `state_record.pending_wake_seconds = 42` and unexpected `stdout` suffix | Expected `DifferentialMismatchError`; observed `Type mismatch at trace.state_record.pending_wake_seconds` and `Value mismatch at trace.cli_steps[2].stdout` | PASS |
| Contract inventory accuracy (`2bf28fc`) | Cross-check `docs/contracts/python-contract-2bf28fc.md` against `git show 2bf28fc:...` | `cli.py:229` / `policy.py:20` `decision` enum check | Expected `"defer" \| "conditional" \| "eligible"`; inventory states `"sleep" \| "stay_awake" \| "unknown"` (`F01`) | FAIL |
