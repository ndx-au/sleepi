# Phase Fix Ledger — P16

- **Phase:** `P16` — Public beta qualification
- **Pass:** 1
- **Reviewed UTC:** 2026-12-15T04:33:00Z
- **Reviewed revision:** `eb0a4f3b0d0ad1a3c1a5db2c68b9d77fe9abaf09` (`verify/p16-pass1` branched from `main`)
- **Verdict:** `PARTIAL` (zero local actionable defects; blocked on external platform & operator trials)
- **Summary:** 3 external blockers (`B01`–`B03`) · 0 actionable local defects · 0 regressed

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `P16-S01` | [#89](https://github.com/ndx-au/sleepi/issues/89) | CLOSED (`completed`) | `eb0a4f3` | PASS | Setup paths (standalone, user, system), boot policies (`awake`, `asleep`, `restore`), and service-manager docs/scripts verified; `tests/test_config_root.py`, `tests/test_recovery.py`, `tests/test_restart_cli.py` passed. |
| `P16-S02` | [#90](https://github.com/ndx-au/sleepi/issues/90) | CLOSED (`completed`) | `eb0a4f3` | PASS | CLI usage/error exit codes (`--bad-flag` -> `2`, `wake` -> `2`), `status`/`summary` JSON stdout, `--check` stderr+JSON (`1` when upstream down), `README.md` examples, and Neon wiki pointer-only ownership verified. |
| `P16-S03` | [#91](https://github.com/ndx-au/sleepi/issues/91) | CLOSED (`completed`) | `eb0a4f3` | PASS | Re-running `scripts/install-user.sh` preserved `config.json`, edited `AGENTS.md` and `svc/test/idle.sh`, and `config.json.state` (`S03_HASH_MATCH=OK`); `sleepi init` refused to overwrite edited files (`rc=1`). |
| `P16-S04` | [#92](https://github.com/ndx-au/sleepi/issues/92) | CLOSED (`completed`) | `eb0a4f3` | PASS | Disposable loopback fixture: `sleepi` front door (`503`), stop releases `:18766` (`curl` `rc=7`), direct upstream `:18767` serves `sleepi-test-upstream`, restart adopts ready upstream (`adopt_ready`, `:18766` serves `sleepi-test-upstream`). |
| `P16-S05` | [#93](https://github.com/ndx-au/sleepi/issues/93) | CLOSED (`completed`) | `eb0a4f3` | PASS | `docs/public-beta-gap-ledger.md` separates `Lab/fixture` passes from external blockers and keeps repo private; updated line 22 to reflect `P15-S01`–`P15-S05` (`#81`–`#85`) closed and `#86`–`#87` open. |
| `P16-S06` | [#94](https://github.com/ndx-au/sleepi/issues/94) | OPEN | `eb0a4f3` | BLOCKED | External platform trials: live macOS (`#46`), FreeBSD (`#47`), WSL 2 (`#48`), and P07 exit review (`#49`) remain open. |
| `P16-S07` | [#95](https://github.com/ndx-au/sleepi/issues/95) | OPEN | `eb0a4f3` | BLOCKED | External operator trials: Frodo Immich (`#22`–`#26`) and developer-service (`#59`–`#60`) trials remain open. |
| `P16-S08` | [#96](https://github.com/ndx-au/sleepi/issues/96) | OPEN | `eb0a4f3` | BLOCKED | Independent phase-exit review awaits closure of `#94` and `#95`. |

## Open external blockers

- [ ] **B01** (`External Blocker`) — **Slice:** `P16-S06` (`#94`) · **Ref:** `docs/public-beta-gap-ledger.md`
  - **First seen:** Pass `1` (`eb0a4f3`) · **Last checked:** Pass `1` (`eb0a4f3`)
  - **Blocker:** Live non-Linux platform matrix qualification (macOS `#46`, FreeBSD `#47`, WSL 2 `#48`, P07 exit `#49`) has not been executed on real host environments. (Debian 13 baseline `#44` and `tests/test_platform_install.py` 5/5 pass locally.)
  - **Required to close:** Complete and close `#46`–`#49` with live host evidence, then close `#94`.

- [ ] **B02** (`External Blocker`) — **Slice:** `P16-S07` (`#95`) · **Ref:** `docs/public-beta-gap-ledger.md`
  - **First seen:** Pass `1` (`eb0a4f3`) · **Last checked:** Pass `1` (`eb0a4f3`)
  - **Blocker:** Live household Frodo/Immich (`#22`–`#26`) and approved developer-service (`#59`–`#60`) operator trials have not been completed.
  - **Required to close:** Complete and close `#22`–`#26` and `#59`–`#60` (or record explicit operator waivers), then close `#95`.

- [ ] **B03** (`External Blocker`) — **Slice:** `P16-S08` (`#96`) · **Ref:** `ROADMAP.md#p16--public-beta-qualification`
  - **First seen:** Pass `1` (`eb0a4f3`) · **Last checked:** Pass `1` (`eb0a4f3`)
  - **Blocker:** Final P16 phase-exit sign-off cannot be closed until `P16-S06` (`#94`) and `P16-S07` (`#95`) are resolved.
  - **Required to close:** Re-run `$ndx-verify-phase P16` after `#94` and `#95` close.

## Exit gate & known-bad control log (Pass 1)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| Pytest targeted suite | `pytest -v tests/test_init_cli.py tests/test_config_root.py tests/test_recovery.py tests/test_platform_install.py tests/test_restart_cli.py` -> `30 passed, 57 subtests passed` | Built-in negative controls in `test_recovery.py`, `test_platform_install.py`, `test_config_root.py` | Missing/untrusted history, unsupported OS markers, missing config rejected as expected | PASS |
| CLI usage & missing config | `status` (`rc=0`), `summary` (`rc=0`) emit valid JSON on stdout | `sleepi --bad-flag` (`rc=2`), `sleepi wake` (`rc=2`), `sleepi --config .../nonexistent.json` (`rc=1`), `scripts/sleepi-system --check` (`rc=1`), `sleepi --check` with upstream down (`rc=1`) | All fail with expected exit codes, stderr diagnostics, and wiki pointer | PASS |
| Local upgrade & state preservation | `scripts/install-user.sh` reinstall preserves `config.json`, edited `AGENTS.md`, `svc/test/idle.sh`, and `config.json.state` (`S03_HASH_MATCH=OK`) | `sleepi init` over edited files | Exited `1` (`refusing to overwrite edited file`), leaving all edited files intact | PASS |
| Direct-access recovery | `sleepi` stopped -> `:18766` released (`curl` `rc=7`) -> direct upstream `:18767` serves -> restart adopts ready upstream (`adopt_ready`) | `sleepi` running with `on_boot: asleep` before upstream start | Front door returns `503` wake page as expected | PASS |
| External platform & operator trials | Lab/fixture items `#89`–`#93` verified | Live macOS/FreeBSD/WSL 2 (`#94`) and Frodo/dev trials (`#95`) withheld | Remain open and tracked as `B01`–`B03` | BLOCKED |
