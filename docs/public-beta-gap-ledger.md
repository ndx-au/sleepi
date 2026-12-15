# Public Beta Gap Ledger

This ledger tracks the [P16 · Public beta qualification](../ROADMAP.md#p16--public-beta-qualification) exit gates and the [PRD public-beta checklist](../PRD.md#ndu-suite-extension--approved-scope).

**Publication posture:** Sleepi’s source repository is public and its published releases are tagged as alpha prereleases. Public-beta qualification still requires the platform, operator trial, and independent review gates below.

**Hard rule:** Lab and disposable fixture passes are labeled **Pass (lab/fixture)** and **never** substitute for completed operator, household, or live non-Linux platform trials.

## Exit-Gate Status

| Gate / Area | Status | Classification | Owning Issue(s) | Notes |
| --- | --- | --- | --- | --- |
| Setup, boot policy & service-manager reconciliation | Pass | Lab/fixture | [P16-S01](https://github.com/ndx-au/sleepi/issues/89) | Standalone (`--config`), user (`~/.sleepi/`), and system (`scripts/sleepi-system`, `/etc/sleepi/config.json`) reconciled on disposable Linux fixtures; `awake`, `asleep`, `restore` and user systemd / Compose / system systemd paths verified. |
| CLI examples & wiki pointer | Pass (pointer-only) / Gap (wiki body) | Lab/fixture + External (Neon) | [P16-S02](https://github.com/ndx-au/sleepi/issues/90) | CLI help, unusable-invocation diagnostics, `init`, `--check`, `status`, `summary`, and `README.md` reconciled against the installed binary. **Neon owns the wiki** (`https://github.com/ndx-au/sleepi/wiki`); pointer-only verification completed; wiki page content remains owned by Neon. |
| Local upgrade & rollback fixtures | Pass | Lab/fixture | [P16-S03](https://github.com/ndx-au/sleepi/issues/91) | Re-running `scripts/install-user.sh` preserves `config.json`, `AGENTS.md`, edited helpers, and `config.json.state`; `sleepi init` refuses to overwrite edited files; rollback restores prior config/state/counts. |
| Direct-access recovery | Pass | Lab/fixture | [P16-S04](https://github.com/ndx-au/sleepi/issues/92) | Loopback disposable fixture verified stopping Sleepi releases front door without destroying `config.json.state`, direct upstream serves, and re-enabling Sleepi adopts ready upstream (`adopt_ready`). Live Frodo Immich rollback remains owned by [P04-S04](https://github.com/ndx-au/sleepi/issues/22). |
| M7 precursor: First-run & recovery | Pass | Lab/fixture (closed) | [P12-S05](https://github.com/ndx-au/sleepi/issues/75) | Independently verified and closed completed. |
| M7 precursor: Service-summary mesh | Pass | Lab/fixture (closed) | [P14-S04](https://github.com/ndx-au/sleepi/issues/79) | Independently verified and closed completed; live `meshd` LAN/tailnet qualification remains external per [ADR 0014](decisions/0014-mesh-aggregate-summary.md). |
| Platform matrix (Debian baseline + live macOS, FreeBSD, WSL 2) | **Blocked / Gap** | External platform trials | [P16-S06](https://github.com/ndx-au/sleepi/issues/94), [P07-S08](https://github.com/ndx-au/sleepi/issues/46)–[P07-S11](https://github.com/ndx-au/sleepi/issues/49), [P18-S03](https://github.com/ndx-au/sleepi/issues/102) | Debian 13 baseline ([P07-S07](https://github.com/ndx-au/sleepi/issues/44)) and unsupported-platform installer refusal ([P07-S02](https://github.com/ndx-au/sleepi/issues/40)) pass. Portable/macOS simulated lifecycle rehearsal ([P18-S01](https://github.com/ndx-au/sleepi/issues/100)) and sanitized comparison/protocol ([P18-S02](https://github.com/ndx-au/sleepi/issues/101)) pass on Linux fixtures (**Pass (lab/fixture)**). Live macOS, FreeBSD, and WSL 2 host trials remain open. |
| Frodo Immich household trial | **Blocked / Gap** | External operator trial | [P16-S07](https://github.com/ndx-au/sleepi/issues/95), [P04-S04](https://github.com/ndx-au/sleepi/issues/22)–[P04-S08](https://github.com/ndx-au/sleepi/issues/26) | Direct-access rollback, boot policies on Frodo, unattended mobile sync, keep/tune/revert decision, and P04 exit review remain open. |
| Developer-service operator trial | **Blocked / Gap** | External operator trial | [P16-S07](https://github.com/ndx-au/sleepi/issues/95), [P10-S02](https://github.com/ndx-au/sleepi/issues/59)–[P10-S03](https://github.com/ndx-au/sleepi/issues/60) | Live approved developer-service trial, rollback rehearsal, and keep/tune/revert review remain open. |
| Python baseline & Rust decision | **Partial / Open** | In-repo M7/M8 gates | [P15-S01](https://github.com/ndx-au/sleepi/issues/81)–[P15-S07](https://github.com/ndx-au/sleepi/issues/87), [P18-S04](https://github.com/ndx-au/sleepi/issues/103) | [P15-S01](https://github.com/ndx-au/sleepi/issues/81)–[P15-S05](https://github.com/ndx-au/sleepi/issues/85) and [P18-S01](https://github.com/ndx-au/sleepi/issues/100)–[P18-S02](https://github.com/ndx-au/sleepi/issues/101) pass (`Lab/fixture`); [P15-S06](https://github.com/ndx-au/sleepi/issues/86) (Python-vs-Rust decision), [P15-S07](https://github.com/ndx-au/sleepi/issues/87) (P15 exit review), and [P18-S04](https://github.com/ndx-au/sleepi/issues/103) remain open pending live host trials ([P18-S03](https://github.com/ndx-au/sleepi/issues/102)). |
| Independent P16 phase-exit review | **Open / Pending** | Independent review | [P16-S08](https://github.com/ndx-au/sleepi/issues/96) | Awaits independent reviewer after implementation slices and blockers are addressed. |

## In-Repo Readiness Checklist (Pre-Publication)

| Check | Status | Details |
| --- | --- | --- |
| Licensing | Pass | MIT License in [LICENSE](../LICENSE) and `pyproject.toml`; dotProgress MIT notice in [.progress/LICENSE](../.progress/LICENSE). |
| Security posture | Pass (in-repo) | Loopback-only defaults (`127.0.0.1`), `0700`/`0600` state/config permissions, advisory state locking, fail-closed JSON/probe validation, no default network/mesh listener. |
| Anonymous standalone install | Pass (lab/fixture) | `scripts/install-user.sh` and `python -m pip install .` succeed without GitHub CLI authentication or a sibling NDU checkout. |
| Private data & history scan | **Gap (history review)** | The initial scan found no secrets or tokens in tracked files. The init CLI regression now reads the vendored [NDU summary fixture](mesh/summary-v1/pinned-ndu-summary.json) from this repository. The full Git history review remains pending. |
| Repository visibility & release | Public source; beta qualification open | GitHub lists v0.1.0-alpha.1 through v0.1.0-alpha.3 as prereleases. The P16 exit review and operator decision still gate beta qualification. |
