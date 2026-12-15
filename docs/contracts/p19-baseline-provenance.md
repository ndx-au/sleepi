# P19 Differential Baseline and Fixture Provenance

Machine-readable record: [p19-baseline-v1.json](p19-baseline-v1.json)
Harness implementation: [tests/p19_diff.py](../../tests/p19_diff.py)
Verification & fault-injection suite: [tests/test_p19_diff.py](../../tests/test_p19_diff.py)

## Provenance

- **Frozen Python reference SHA**: `2bf28fc48f71b5cfa0965cb054026de6e953d613` (`2bf28fc`)
- **Base repository revision**: `530a6ef042789c127d994a3d767c71159b362803`
- **Python runtime**: `3.12.13`
- **OS / Architecture**: `Linux 6.12.121+deb13-amd64 (x86_64)` (disposable loopback fixture, `/mnt/build/` scratch, no live services or private host data)
- **Workload parameters**:
  - `service_id`: `diffsvc`
  - `min_awake_seconds`: `60`
  - `stream_bytes`: `131072` (`sha256: feb1e4409d009e0ec502eaabe321f86b5197a881e9b765252ec8a75d6957596d`)

## Normalization Contract

Only the following documented nondeterministic fields are normalized prior to strict equality comparison (`compare_traces`):

1. `temp_root`: Replace disposable temporary directory path with `<ROOT>`.
2. `ephemeral_port`: Replace ephemeral loopback ports in URLs/listen strings with `<PORT>`.
3. `boot_id`: Replace host boot UUID in saved state with `<BOOT_ID>`.
4. `daemon_instance`: Replace per-launch daemon UUID with `<DAEMON_INSTANCE>`.
5. `timestamps_ns`: Replace monotonic nanosecond fields (`ready_ns`, `observed_ns`, `decision_expires_ns`) with `<NS>`.

Exit codes, HTTP status codes, raw streaming response byte length and SHA-256, ordered lifecycle hook actions (`["start"]`), and state semantics (`stable`, `transition`, `wake_hold.seconds`) are compared strictly without normalization.

## Cold & Warm Baseline Measurements

| Phase | Metric | Measured Value |
| --- | --- | --- |
| Cold (run 1) | `cold_startup_ms` (launch to `503 asleep`) | `337.689 ms` |
| Cold (run 1) | `wake_to_ready_ms` (`POST /.sleepi/wake` to `200`) | `85.632 ms` |
| Cold (run 1) | `daemon_rss_bytes` | `40452096` (~38.6 MiB) |
| Warm (run 2) | `warm_request_ms` (128 KiB `/stream` relay) | `3.318 ms` |
| Warm (run 2) | `stream_byte_length` / `sha256` | `131072` / `feb1e440...` |
| Warm (run 2) | `daemon_rss_bytes` | `40505344` (~38.6 MiB) |
| Double replay | `double_replay_equal` | `true` (zero normalized diff) |
