# Trial Host Retirement and Replacement-Baseline Protocol

This protocol governs how Sleepi qualification trials (`P04`, `P07`, `P10`, `P16`, `P18`) handle a retired, decommissioned, or replaced trial host.

## Rules

1. **Do not silently swap hosts or baselines.** If an approved trial host retires or becomes unavailable, mark its open trial slices as blocked/retired rather than substituting another host's results under the old baseline.
2. **Document the replacement baseline first.** Before restarting any trial on a replacement host:
   - Record the replacement host's sanitized hardware/OS class, supervisor type, and Python version.
   - Pin the exact git revision (`git rev-parse HEAD`) used for the replacement baseline.
   - Run the `P18-S01` disposable loopback rehearsal (`scripts/p18-rehearsal.sh`) and `P18-S02` comparison capture on the replacement host and record the baseline separately from prior-host and `simulation/fixture` data.
3. **Require explicit operator approval before restarting.** Trials on the replacement host may restart **only** after the responsible operator explicitly approves the replacement baseline on the tracking issue(s) (`#102` / `#46`–`#48` / `#22`–`#26` / `#59`–`#60`).
4. **Preserve missing-platform gaps.** A replacement host for one platform (e.g. Debian) never closes missing-platform gaps for unverified platforms (`macOS`, `FreeBSD`, `WSL 2`) in [the public-beta gap ledger](../public-beta-gap-ledger.md) or [platform support](../platform-support.md).

## Read the Linux fixture report

Run `python -m tests.p18_evidence --p15-json "$TMPDIR/p15.json" --out "$TMPDIR/p18.json"`
with the P15 report from `python -m tests.p15_baseline --out "$TMPDIR/p15.json"`.
The P18 CLI runs its portable rehearsal in simulation mode. It keeps the live
host section empty and the platform gaps unverified. Confirm publication
posture separately before making a beta decision.

The P15 application-readiness median measures only the application phase of
the wake fixture. The P18 startup value measures its wait for the supervisor
status and front door. The P15 end-to-end wake median uses a staged service and
checks the expected proxied response, while the P18 wake observation ends at
the first successful proxied health response. The report lists these values
with their own boundaries and makes no matched wake comparison.

Reject and regenerate an input report when a required metric is missing or
malformed. P15 tick and byte counts are nonnegative integers, with null allowed
for unavailable PSS. CPU percentage stays between zero and 100. Timing values
are finite and nonnegative. The P18 CLI validates this data before writing its
report.
