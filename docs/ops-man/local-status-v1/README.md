# Ops Man local status v1 examples

Synthetic Sleepi local operator status and cancellation vectors for Ops Man
fixture consumers. These are not NDU mesh aggregate frames.

| Pin | Value |
| --- | --- |
| Sleepi local status schema | `1` (`sleepi.local_status.LOCAL_STATUS_SCHEMA`) |
| NDU protocol revision | `09d0941` (`protocol/README.md`, `protocol/examples/summary.json`) |
| Decision | [0012-local-status-and-cancel.md](../../decisions/0012-local-status-and-cancel.md) |

Each JSON file states `expected_consumer` as `accept`, `unknown` or `reject`.
Missing observations stay unknown. Never coerce missing eligibility to true.

Replay with:

```sh
python -m unittest -v tests.test_local_status.LocalStatusExamples
```
