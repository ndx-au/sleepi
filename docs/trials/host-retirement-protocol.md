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
