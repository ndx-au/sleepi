# Phase Fix Ledger — P11

- **Phase** P11 — Coordinate cold starts with an optional resource governor
- **Pass** 1
- **Reviewed UTC** 2026-12-14T22:22:49Z
- **Reviewed revision** `e64a22158e874a98007c397cc9a73631c6807e4d` (`auto/review11`)
- **Verdict** NEEDS_FIXES
- **Summary** 3 open · 0 verified fixed · 0 regressed

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| P11-S01 | #61 | OPEN | e64a221 | FAIL | Provisional simulator diverges from published examples |
| P11-S02 | #62 | OPEN | e64a221 | FAIL | Client cannot acquire published grants |
| P11-S03 | #63 | OPEN | e64a221 | FAIL | Ambiguous grant permits launch |
| P11-S04 | #64 | OPEN | e64a221 | FAIL | Local tests pass with incompatible fixture |
| P11-S05 | #65 | OPEN | e64a221 | BLOCKED | Pending pairing and integrated prerequisites |

## Open findings

- [ ] **F01** (Blocker) — P11-S01/S02 #61 #62, docs/startup-v1.json
  - First seen and last checked in pass 1 at e64a221. Download [Resource Cop d4b8de8 examples](https://github.com/ndx-au/resource-cop/blob/d4b8de8dd21ca05883f70cf1e17fa166ac8ed684/docs/contracts/startup-v1.json) as rc.json.
  - With rc loaded as JSON, run `Provider().respond(rc["begin"],0)` and `validate(rc["grant"],15000)` using tests.startup_provider and sleepi.admission. Expected ready and valid grant. Observed invalid and AdmissionError.
  - Align docs, configuration, client and simulator with [P12](https://github.com/ndx-au/resource-cop/blob/d4b8de8dd21ca05883f70cf1e17fa166ac8ed684/docs/decisions/0002-startup-capacity.md). Exercise JSON-RPC begin, peer identity, storage checks, retry, 1–60 second grants, elapsed time and provider restart against shared examples.
- [ ] **F02** (Blocker) — P11-S03 #63, src/sleepi/admission.py exchange
  - First seen and last checked in pass 1 at e64a221. Return a matching grant with ttl_ms 6000 and printable reason from a private Unix socket, replacing status with `"status":"expired","status":"granted"`. Enter `reserve(Admission(socket,1024,2),"a",1,print)`.
  - Expected rejection. The launch context was entered. Reject ambiguous replies including nested duplicate keys and demonstrate zero installed starts.
- [ ] **F03** (Blocker) — P11-S05 #65, paired trial
  - First seen and last checked in pass 1 at e64a221. Resource Cop main d4b8de8 published shared examples, without a qualified paired provider. The provisional simulation cannot prove real coordination.
  - After #53, #57 and #64, record both revisions and start two isolated services against one provider slot. Verify visible waiting, one startup at a time and eventual recovery after interrupting the holder.

## Verified fixed (awaiting full phase clearance)

None.

## Exit gate & known-bad control log (Pass 1)

Linux CPython 3.12.13, isolated wheel and runtime. Run `uv pip install .` then `python -m unittest -v tests.test_startup_contract tests.test_admission tests.test_operator_commands tests.test_wake_cli`. 18 passed, two optional browser skips. Scoped Ruff checks and format passed.

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| Local one-slot lifecycle | A then B with visible wait | Duplicate starts, early retry, leaked holder, passive acquire | Each raised the expected assertion | PASS |
| Recovery | Dropped replies and interrupted holder | Conflicting grant statuses | Expected defer, entered launch | FAIL |
| Conformance | Provisional replay | Published P12 examples | Expected compatibility, rejected begin and grant | FAIL |
| Paired trial | Pending provider | Pending real holder interruption | No paired evidence | BLOCKED |
