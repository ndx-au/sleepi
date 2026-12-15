# Phase Fix Ledger — P12

- **Phase:** `P12` — First run and configuration recovery
- **Pass:** 1
- **Reviewed UTC:** 2026-12-15T04:07:03Z
- **Reviewed revision:** `95b6e24af99e06222ba233ea81d3daa9b00593ca` (`main`, P12 implementation at `328d2f9021708101ba04cbc58baf58a3da274454`)
- **Verdict:** `NEEDS_FIXES`
- **Summary:** 1 open · 0 verified fixed · 0 regressed

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `P12-S01` | `#67` | CLOSED (`completed`) | `95b6e24` | PASS | Standalone non-editable wheel `sleepi init` + unit tests pass; `0700`/`0600` permissions, atomic write, absolute paths, zero listeners/probes/mesh. |
| `P12-S02` | `#69` | CLOSED (`completed`) | `95b6e24` | PASS | `sleepi init --guide` and 4-state recovery (`missing`, `malformed`, `unreadable`, `ready`) + unusable invocation usage/wiki pass. |
| `P12-S03` | `#70` | CLOSED (`completed`) | `95b6e24` | PASS | Idempotent rerun, edit refusal preserving user changes, and `SLEEPI_INIT_FAIL_AFTER` cancel safety pass. |
| `P12-S04` | `#74` | OPEN (`reopened`) | `95b6e24` | FAIL | Reopened `#74` for `F01`: `tests.test_init_cli.InitCLI.test_bare_serve_check_and_ndu_deferred_activation` failed intermittently on transient `checking service readiness` response. |
| `P12-S05` | `#75` | OPEN | `95b6e24` | FAIL | Held open pending resolution of `F01` and Pass 2 verification. |

## Open findings

- [ ] **F01** (`Minor`) — **Slice:** `P12-S04` (`#74`) · **Ref:** `tests/test_init_cli.py:328-342`
  - **First seen:** Pass `1` (`95b6e24af99e06222ba233ea81d3daa9b00593ca`) · **Last checked:** Pass `1` (`95b6e24af99e06222ba233ea81d3daa9b00593ca`)
  - **Defect:** `InitCLI.test_bare_serve_check_and_ndu_deferred_activation` breaks out of its HTTP polling loop on the first response instead of waiting until the daemon settles from `checking service readiness` to `asleep`, causing intermittent `AssertionError: 'asleep' not found` failures.
  - **Reproduce:** `python -m unittest tests.test_init_cli tests.test_config_cli tests.test_config_root tests.test_check_cli -v`
  - **Expected vs observed:** Expected the test to poll until `"asleep"` appears (or deadline expires); observed `AssertionError: 'asleep' not found in '<!doctype html>...<title>checking service readiness · sleepi</title>...'`.
  - **Required to close:** Update `tests/test_init_cli.py:328-338` to continue polling until `"asleep" in asleep_body.lower()` before breaking (up to the deadline), re-run `tests.test_init_cli`, and re-verify in Pass 2.

## Verified fixed (awaiting full phase clearance)

None yet.

## Exit gate & known-bad control log (Pass 1)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| No listeners/probes/lifecycle during init | `sleepi init` from non-editable wheel in empty `HOME`; port `18766` unbound, no `start.count` | Bind ephemeral TCP listener during inventory | Port inventory detects newly bound listener | PASS |
| Safe permissions / atomic writes | Root `0700`, `config.json` `0600`, helpers `0700`, `server.py` `0600` via temp+fsync+chmod+replace | `chmod 0644` on `config.json` | Mode check rejects `0644 != 0600` | PASS |
| Cancel / idempotence / no overwrite | Second `sleepi init` exits 0 (`unchanged:`); edited config refused (exit 1); `SLEEPI_INIT_FAIL_AFTER` leaves `classify_config == "missing"` and zero `.sleepi-init-*` | Truncated/leftover config or overwritten edit | `classify_config` != `"missing"` / byte diff fails | PASS |
| Ready bare serve + `--check` | `--check` emits JSON without `start.count` or `config.json.state`; bare `sleepi` settles to `asleep` when polled until settled | Test polling loop breaking on first `checking` response | `tests/test_init_cli.py:342` failed (`F01`) | FAIL (`F01`) |
| NDU deferred activation | Zero `meshd` processes during init/`--check`/serve; NDU `09d0941` `summary.json` shape verified | Process inventory check for `meshd` | Any `meshd` cmdline match fails inventory | PASS |
