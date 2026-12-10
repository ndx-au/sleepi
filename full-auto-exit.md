# Full-auto exit report

Outcome: `PARTIAL_WITH_BLOCKERS`. Four phases passed independent review. P04 is partial. Twenty of 25 issues closed as completed; zero phases are unmapped. Branch: `ndx-au/sleepi main`. Evidence through `a0c581d`. Closed out at 2026-12-10T09:57:21+00:00.

The run began on 2026-12-10 at 02:39 UTC at revision `17f31d6`. All 25 roadmap slices map to issues in ndx-au/sleepi.

| Phase | Milestone | Independent result | Fix passes | Completed slices |
| --- | --- | --- | ---: | ---: |
| P00 | M0 | [Configuration and read-only checks](https://github.com/ndx-au/sleepi/issues/5), signed `663e177` | 1 | 4/4 |
| P01 | M1 | [Single-URL manual wake](https://github.com/ndx-au/sleepi/issues/9), signed `ce14ef5` | 1 | 4/4 |
| P02 | M1 | [Automatic sleep and live decisions](https://github.com/ndx-au/sleepi/issues/14), signed `6dcda51` | 1 | 5/5 |
| P03 | M1 | [Supervision, reboot and rollback](https://github.com/ndx-au/sleepi/issues/18), signed `8709eaf` | 0 | 4/4 |
| P04 | M2 | Partial · [Disposable trial and outstanding field gates](https://github.com/ndx-au/sleepi/issues/26) | 0 | 3/8 |

No phase-fix ledger remains.

## Frodo observations

The disposable Immich trial used the installed Python build at `8709eaf`. Two pairs of five-minute windows showed 723 and 736 MiB more median available host memory while asleep. Host idle CPU increased by 0.68 and 0.57 percentage points. Browser wake took 17.7 seconds to restore the application. [Published workload, methods and samples](https://github.com/ndx-au/sleepi/tree/cd25275/docs/trials/p04/8709eaf)

The operator authorized shorter real-time fixture cycles and retained the 1,800-second configuration default. DNS for the Android trial was activated on the mesh and verified from Frodo using the normal Immich hostname. [Timing decision](https://github.com/ndx-au/sleepi/commit/e87516d) · [DNS configuration](https://github.com/ndx-au/terraform-headscale/pull/65)

The independent reviewer verified a 60-second cycle with a single stop at 62.24 seconds and rejected a premature stop. The repeat resource trial stopped after the operator reported interruptions. Three windows had 61 samples and the final awake window had 21 of 61. All disposable trial processes and containers were stopped. The fresh four-window comparison remains incomplete. [Independent timing](https://github.com/ndx-au/sleepi/issues/26#issuecomment-7581620471) · [Shutdown and preserved measurements](https://github.com/ndx-au/sleepi/issues/26#issuecomment-7582140663)

## External qualification and resume order

The operator confirmed Android sign-in, local access and recurring SSH disconnects. Frodo uses Wi-Fi for its default route. Wi-Fi reassociations were observed; the cause of individual SSH drops remains unverified. Re-establish reliable supervision and arrange a current witnessed window before resuming disruptive work. Finish the independent resource comparison in a stable window.

1. **Household deployment and rollback.** The candidate wheel and rollback rehearsal cover both ingress routes. Verify the intended instance and test asset through the signed-in Android app and usual browser route, and confirm test-album backup is enabled. With an independent witness, check production activity signals and rehearse restoring both original routes. [Deployment handoff](https://github.com/ndx-au/sleepi/issues/22#issuecomment-7580015353)
2. **Physical reboot.** Confirm a fresh authenticated off-host management connection and the operator's current availability. Exercise the boot policies on Frodo and restore the selected policy afterwards. The five-row P03 guest matrix qualified the prototype. Physical-host evidence belongs to [the Frodo reboot issue](https://github.com/ndx-au/sleepi/issues/23#issuecomment-7580016004).
3. **Unattended Android backup.** While Immich is asleep, trigger an actual background backup from the signed-in Android app. Correlate its request with the sleeping response, backend state and unchanged start count. Deliberately wake the service afterwards and check recovery. [Android trial](https://github.com/ndx-au/sleepi/issues/24#issuecomment-7580016623)
4. **Operator decision.** Record keep, tune or revert after the operator sees the measured resources and wake delay and observes the household service. [Decision record](https://github.com/ndx-au/sleepi/issues/25#issuecomment-7581409073)
5. **M2 review.** Have the independent reviewer verify the live observations and reconcile the five remaining issues following each transition. [Phase review](https://github.com/ndx-au/sleepi/issues/26)
