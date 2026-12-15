# Sleepi Python Behavioral Contract Inventory (`2bf28fc`)

Reference commit: `2bf28fc48f71b5cfa0965cb054026de6e953d613` (`2bf28fc`)
Decision: [ADR 0015](../decisions/0015-rust-runtime.md)

This document inventories the complete public behavioral contract of the Python Sleepi runtime frozen at `2bf28fc`. Every contract surface is cross-referenced to its authoritative module, schema, script, or fixture at `2bf28fc`.

---

## 1. Public CLI Commands, Flags, Exit Codes, and Output Modes

Authoritative modules: `src/sleepi/cli.py`, `src/sleepi/init.py`, `src/sleepi/daemon.py`, `src/sleepi/tui.py`, `src/sleepi/compose.py`, `src/sleepi/status.py`, `src/sleepi/operator.py`.

Entry point: `sleepi = "sleepi.cli:main"` (`pyproject.toml`).

### 1.1 `sleepi init [--guide|-g|-h|--help]`

Handled before `argparse` so first-run setup works without an existing configuration (`src/sleepi/cli.py`).

- `sleepi init`: Creates `~/.sleepi/` (`0o700`), writes `~/.sleepi/AGENTS.md`, `~/.sleepi/COMPOSE.md`, `~/.sleepi/svc/test/*`, and `~/.sleepi/config.json` (only if missing; preserves existing files), validates the generated config via `load_config`, and prints human-readable setup output.
- `sleepi init --guide` / `-g`: Prints recovery and setup guidance including `WIKI_URL` (`https://github.com/ndx-au/sleepi/wiki`) without modifying files.
- `sleepi init -h` / `--help`: Prints init usage and `WIKI_URL`, exits `0`.
- Unrecognized argument to `init`: Prints `sleepi: error: unrecognized init argument: <arg>` + usage hint to `stderr`, exits `2`.

### 1.2 Daemon & Client Subcommands (`sleepi [view] [service] [flags]`)

| Invocation | Mode / Behavior | Output | Exit Codes | Source |
| --- | --- | --- | --- | --- |
| `sleepi [--config PATH] [--state-dir PATH]` | Foreground daemon serving front doors, status sockets, operator sockets, and optional mesh socket | Log lines (`logging.INFO`, `%(message)s`) | `0` on clean exit / `SIGINT`; `1` on config or runtime `OSError`/`ValueError` | `cli.py`, `daemon.py` |
| `sleepi --check [--config PATH]` | One-shot check of each configured service (prefers live status socket if fresh/valid; falls back to offline `observe_idle` + `decide_shutdown`) | One JSON object per service on `stdout` (NDJSON); probe errors on `stderr` | `0` if all probes succeed; `1` if any probe fails or config error | `cli.py`, `status.py`, `probe.py`, `policy.py` |
| `sleepi status [--config PATH]` | Read-only operator snapshot of all services via `.op` Unix sockets | JSON array of `local-status-v1` objects on `stdout` | `0` on success; `1` on error | `cli.py`, `operator.py`, `local_status.py` |
| `sleepi summary [--config PATH]` | Export privacy-preserving mesh aggregate (`providers.sleepi`) from `operator_snapshot` | Single JSON object (`version: 1`, `providers.sleepi: {age_ms, awake, asleep}`) on `stdout` | `0` on success; `1` on error | `cli.py`, `mesh_summary.py`, `operator.py` |
| `sleepi wake <service_id> [--config PATH]` | Request wake for `<service_id>` with `service.min_awake_seconds` via `.op` socket | Silent on success; error to `stderr` | `0` on accepted wake; `1` on unknown service / `OSError` / `ValueError` | `cli.py`, `operator.py` |
| `sleepi cancel <service_id> [--config PATH]` | Cancel a pending capacity wait for `<service_id>` via `.op` socket | Silent on success; error to `stderr` | `0` on success; `1` on unknown service / `OSError` / `ValueError` | `cli.py`, `operator.py` |
| `sleepi tui [--config PATH]` | Interactive line-oriented terminal UI (`stdin`/`stdout` must be TTYs) | Interactive text screen (`Sleepi services`) | `0` on quit; `1` if not a TTY or error | `cli.py`, `tui.py` |
| `sleepi dashboard [--listen HOST:PORT] [--config PATH]` | Opt-in HTTP operator console (default listen: `127.0.0.1:8765`, loopback/private IPs only) | HTTP server | `0` on clean exit; `1` on error | `cli.py`, `dashboard.py` |

### 1.3 Argument & Config Error Exit Codes

- `2`: Invalid CLI arguments (`_CliParser.error`: `wake`/`cancel` without/with extra service ID, operator client with `--check` or `--state-dir`, `--listen` without `dashboard`, unknown flags).
- `1`: Config missing, unreadable, malformed, or `ConfigError` (`_load_or_diagnose` prints diagnostic + `sleepi init` / `WIKI_URL` to `stderr`).
-Note: `src/sleepi/compose.py` is an internal/library helper for Compose inspection and generation (not exposed as a `sleepi` CLI subcommand at `2bf28fc`).

### 1.4 `--check` JSON Output Schema (`cli.py`)

Each service prints one JSON line with keys:
`id`, `idle_seconds` (`int | null`), `probe_error` (`{"kind": ..., "message": ...} | null`), `idle_after_seconds`, `min_awake_seconds`, `remaining_min_awake_seconds` (`int | "unknown"`), `veto_inflight_requests` (`bool`), `request_veto_active` (`bool | "unknown" | "not_applicable"`), `decision` (`"defer" | "conditional" | "eligible"`), `decision_reasons` (`list[str]`), `observation_source` (`"live" | "offline"`), plus live identity fields when `observation_source == "live"`.

---

## 2. HTTP Front-Door, Dashboard, Unix-Socket, and Mesh Endpoints

### 2.1 HTTP Front-Door Proxy (`src/sleepi/daemon.py`, `src/sleepi/proxy.py`, `src/sleepi/wake_page.py`)

Each configured service binds an `aiohttp` HTTP server on `service.listen`:

- **`POST /.sleepi/wake`**:
  - Requires `Content-Type: application/x-www-form-urlencoded` (else `415`).
  - Captures `wake_admission` during `expect_request` (before `100 Continue` yield).
  - Parses `seconds` (ASCII decimal nonnegative integer) and `return_to` (sanitized via `return_path`, must start with `/`, no `\` or `#`, printable ASCII `33..126`, else `/`).
  - Invalid `seconds` returns `400` HTML wake page with `role="alert"` validation message.
  - Valid wake calls `lifecycle.begin_wake(seconds)` (guarded by admission token so duplicate/stale forms do not double-wake) and returns `303 See Other` with `Location` (`/.` prefixed if `target.startswith("//")`) and `Cache-Control: no-store`.
- **Non-POST `/.sleepi/wake`**: Returns `405 Method Not Allowed` with `Allow: POST`.
- **All other paths when `lifecycle.state != "ready"`**:
  - Returns `503 Service Unavailable` HTML wake page (`Cache-Control: no-store`; `Retry-After: 1` and `<meta http-equiv="refresh" content="1">` when `state` is `checking`, `starting`, or `stopping`; `<form method="post" action="/.sleepi/wake">` when `lifecycle.can_wake`).
- **All other paths when `lifecycle.state == "ready"` (`HttpProxy.forward`)**:
  - `CONNECT` or `Upgrade` != `websocket`: `501 HTTP protocol upgrades are unavailable.\n`.
  - Non-`/`-prefixed `raw_path`: `400 An HTTP path is required.\n`.
  - **HTTP relay (`_forward_http`)**: Streams request body in `64 KiB` chunks (`CHUNK_SIZE = 65536`), strips hop-by-hop headers (`HOP_HEADERS` + `Connection` tokens + `expect`, `host`), preserves `Authorization` vs upstream userinfo (`origin()` when `Authorization` present), disables redirects (`allow_redirects=False`), disables `send_once` retries on lost connection (`503 Upstream unavailable.\n`), streams upstream response chunks (`_write_http`) and aborts transport on mid-body upstream failure so incomplete body never looks like clean EOF.
  - **WebSocket relay (`_forward_websocket`)**: Requires `GET` + valid WS upgrade (`400` otherwise); strips `WEBSOCKET_NEGOTIATION_HEADERS` + `expect`, `host`, `content-length`; captures `101` handshake headers via `websocket_handshake` (non-101 raises `UpgradeRejected` and relays the HTTP response; `WSServerHandshakeError` returns `502`); relays `TEXT`, `BINARY`, `PING`, `PONG`, `CLOSE` bidirectionally with `2s` close timeout (`autoping=False`, `autoclose=False`, `compress=False`).
  - **Upstream unreachable (`ClientConnectorError`)**: Calls `lifecycle.connection_lost(generation)`; returns `503` if still `ready`, else falls through to `wake_page`.

### 2.2 Opt-In HTTP Dashboard (`src/sleepi/dashboard.py`, `src/sleepi/dashboard_page.py`)

- Default listener: `127.0.0.1:8765`. `_listener()` accepts only `localhost:port` or loopback/RFC1918/CGNAT/ULA private IPv4/IPv6 `host:port`.
- **Middleware (`boundary`)**: Enforces exact `Host == authority`, `Origin == http://<authority>` (mandatory on `POST`, checked if present on `GET`), and rejects `Sec-Fetch-Site: cross-site` with `403 Forbidden`. `client_max_size=4096`.
- **Security headers**: `Cache-Control: no-store`, strict `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`.
- **Routes**:
  - `GET /`: HTML dashboard (`PAGE`).
  - `GET /dashboard.js`: JS client (`SCRIPT`).
  - `GET /api/status?poll=<nonce>`: Validates `poll` (`[a-zA-Z0-9-]{1,80}`, else `400`), returns `{"poll": nonce, "services": rows}`.
  - `POST /api/wake`: Requires `application/json`, exact keys `{"id", "seconds"}` (`seconds` int in `0..9007199254740991`), returns `202 Wake accepted` (`404` unknown service, `409` invalid wake state, `503` daemon unreachable).

### 2.3 Local Unix Sockets (`src/sleepi/status.py`, `src/sleepi/operator.py`, `src/sleepi/local_status.py`)

Base directory: `${XDG_RUNTIME_DIR:-/tmp}/sleepi-<uid>/` (must be directory owned by `uid`, mode `0o700`, no group/other bits). Socket filename: `<sha256(service.listen)[:24]>` + suffix.

- **Status socket (`<hash>.sock`)**: Read-only, newline-delimited JSON: `{"schema": 1, "config": <sha256>, "expires_ns": <int>, "report": <check_report>}`. `READ_SECONDS = 0.5`.
- **Operator socket (`<hash>.op`)**: Newline-delimited JSON RPC:
  - `{"op": "status"}` -> `local-status-v1` snapshot (`schema: 1`, `id`, `state` in `{checking, asleep, starting, ready, failed, stopping, unavailable}`, `reason`, `lifecycle_reason`, `decision_reason`, `remaining_min_awake_seconds`, `min_awake_seconds`, `can_wake`, `daemon_instance`, `observed_ns`, `freshness`, `decision`, `decision_expires_ns`, `pending_wait`). Fixtures: `docs/ops-man/local-status-v1/`.
  - `{"op": "wake", "seconds": <int>}` -> triggers `begin_wake(seconds)`.
  - `{"op": "cancel", "wait_identity": <str>, "wait_generation": <int>}` -> cancels `pending_wait` only when identity, generation, and `cancellation_eligible == True` match (`classify_cancel`).

### 2.4 Mesh Aggregate Summary (`src/sleepi/mesh_summary.py`, `src/sleepi/mesh_share.py`)

- Opt-in via top-level `mesh: {"share": true}` in config (default `false`).
- Unix socket: `${XDG_RUNTIME_DIR:-/tmp}/sleepi-<uid>/mesh-summary.sock`.
- Accepts `{"op": "summary"}` or `{"op": "snapshot"}` (or no `op`); rejects control ops (`wake`, `cancel`, `sleep`, `stop`, `start`) and control fields.
- Output frame (`MESH_SUMMARY_VERSION = 1`, `MAX_FRAME_BYTES = 16384`): `{"ok": true, "document": {"version": 1, "providers": {"sleepi": {"age_ms": <int>, "awake": <int>, "asleep": <int>}}}}`.
- Privacy fail-closed: `FORBIDDEN_KEYS` rejected at any nesting depth. Fixtures: `docs/mesh/summary-v1/`.

---

## 3. Configuration Schema, Discovery Precedence, Validation, and Defaults

Authoritative sources: `src/sleepi/config.py`, `src/sleepi/cli.py`, `scripts/sleepi-system`, `docs/configuration.md`, `docs/startup-v1.json`.

- **Discovery precedence**:
  1. Explicit `--config PATH` (last `--config` wins in `argparse`).
  2. System wrapper `/usr/local/bin/sleepi-system` (`scripts/sleepi-system`) prepends `--config /etc/sleepi/config.json` before `"$@"`, so a subsequent user `--config` still overrides it.
  3. Default when `--config` is omitted: `~/.sleepi/config.json` (`selected_config(None)`).
  - Note: Legacy `./sleepi.json` is not auto-discovered at `2bf28fc` without `--config ./sleepi.json`.
- **Root schema**: JSON object with allowed keys `{"services", "mesh"}`. `services` must be a non-empty array with unique `id` strings. `mesh` (optional) allows `{"share": bool}` (default `false`).
- **Service schema** (allowed keys: `id`, `listen`, `upstream`, `idle`, `wake`, `start`, `stop`, `ready`, `on_boot`, `admission`):
  - `id`: non-empty, non-whitespace-only string.
  - `listen`: `host:port` (or `[ipv6]:port`), port `1..65535`.
  - `upstream`: absolute `http://` or `https://` URL without fragment or control/whitespace chars.
  - `on_boot`: `"awake" | "restore" | "asleep"` (required, no default).
  - `idle`: object with `probe` (required), `after_seconds` (int >= 0, default `1800`), `poll_seconds` (int >= 1, default `60`), `timeout_seconds` (int >= 1, default `5`), `veto_inflight_requests` (bool, default `true`).
  - `wake`: optional object `{min_awake_seconds}` (int >= 0, default `idle.after_seconds`).
  - `start` / `stop`: `{"argv": [executable, ...]}` (non-empty array of NUL-free strings).
  - `ready`: `{"probe": ..., "deadline_seconds": int >= 1, "absent_probe": {"argv": ...} (optional)}`.
  - `admission` (optional, `docs/startup-v1.json`): `socket` (absolute path), `memory_bytes` (1..2^63-1), `wait_seconds` (1..3600, default `30`), `destination` (absolute dir, no `..`, <= 4096 bytes), `expected_bytes` (1..2^63-1); requires `ready.absent_probe` and `ready.deadline_seconds <= 55`.

---

## 4. Lifecycle Hooks, Probes, Timeouts, and Failure Semantics

Authoritative modules: `src/sleepi/lifecycle.py`, `src/sleepi/probe.py`, `src/sleepi/activity_json.py`, `src/sleepi/commands.py`, `src/sleepi/policy.py`, `src/sleepi/admission.py`.

- **Command execution (`commands.py`)**: `create_subprocess_exec(*argv, stdin=DEVNULL, stdout=PIPE if capture else DEVNULL, stderr=DEVNULL, start_new_session=True on POSIX)`. Cancellation sends `SIGKILL` to process group (`os.killpg`) and drains/waits. Non-zero exit or signal raises `CommandError`.
- **Probes (`probe.py`)**:
  - `type: "command"`: runs `argv` with `capture=True` under `idle.timeout_seconds`.
  - `type: "http"`: `GET` via `httpx.AsyncClient(timeout=None, trust_env=False)` under `idle.timeout_seconds`; requires `2xx` status.
  - Response JSON (`activity_json.py`): must be JSON object with `idle_seconds` as nonnegative `int` (not `bool`). Errors classified as `"failed" | "timeout" | "malformed"`.
- **Shutdown policy (`policy.py`)**: `decide_shutdown` returns `ShutdownDecision(outcome, reasons)` with `outcome` in `"defer" | "conditional" | "eligible"`. Yields `"defer"` on failed/active/below-threshold idle (`idle_seconds is None`, `0`, or `< after_seconds`), remaining `min_awake_seconds` (`> 0`), active request veto (`veto_inflight_requests and request_veto_active is True`), or changed HTTP activity (`request_activity_changed`); `"conditional"` when `remaining_min_awake_seconds is None` or (`veto_inflight_requests and request_veto_active is None`); and `"eligible"` only when all shutdown conditions are met.
- **Startup capacity (`admission.py`)**: JSON-RPC 2.0 (`schema_version: 1`, `method: "startup_lease"`, ops `begin`, `acquire`, `release`) over `admission.socket` (`1s` exchange timeout, `8192`-byte line limit). Never consulted for shutdown.

---

## 5. Bundled Service, User-Kit, and Supervision Files

Authoritative sources: `pyproject.toml`, `share/user-kit/`, `docs/systemd/`, `scripts/install-user.sh`, `scripts/sleepi-system`.

- `share/user-kit/`: `AGENTS.md`, `COMPOSE.md`, `svc/test/{AGENTS.md, absent.sh, idle.sh, server.py, start.sh, stop.sh}` (installed to `share/sleepi/user-kit` via `pyproject.toml` `data-files` and copied to `~/.sleepi/` by `sleepi init` and `install-user.sh`).
- `docs/systemd/sleepi.service`: `Type=exec`, `User=sleepi`, `Group=sleepi`, `WorkingDirectory=/etc/sleepi`, `StateDirectory=sleepi` (`0700`), `RuntimeDirectory=sleepi` (`0700`), `Environment=XDG_RUNTIME_DIR=/run/sleepi`, `ExecStart=/opt/sleepi/bin/sleepi --config /etc/sleepi/config.json --state-dir /var/lib/sleepi`, `Restart=on-failure`.
- `scripts/install-user.sh`: Refuses root (`id -u == 0`), checks platform (`linux`, `macos`, `freebsd`, `wsl`), creates `~/.local/share/sleepi/venv`, `~/.local/bin/sleepi`, and `~/.sleepi/svc/test/*` without overwriting existing user config.
- `scripts/sleepi-system`: System wrapper invoking `${SLEEPI_BIN:-/opt/sleepi/bin/sleepi} --config /etc/sleepi/config.json "$@"`.

---

## 6. Durable Local State, Boot Identity, Locking, and Recovery

Authoritative modules: `src/sleepi/state.py`, `src/sleepi/recovery.py`, `src/sleepi/boot.py`.

- **State directory & locking (`StateStore.open`)**: Creates directory (`0o700`), opens with `O_RDONLY | O_DIRECTORY | O_NOFOLLOW`, acquires non-blocking `fcntl.flock(LOCK_EX | LOCK_NB)` (fails if another daemon holds the directory), `fsync`s parent directory.
- **Record layout (`StateStore.path_for`, `save`, `load`)**:
  - Filename: `<sha256(service_id.encode("utf-8", "surrogatepass"))>.json`.
  - Schema v1 fields (strict exact key set, duplicate keys rejected): `version` (`1`), `service_id`, `boot_id` (UUID string), `stable` (`"ready" | "asleep" | null`), `transition` (`"starting" | "stopping" | null`), `wake_hold` (`{"seconds": int, "ready_ns": int} | null`), `pending_wake_seconds` (`int | null`).
  - Atomic write: `NamedTemporaryFile(dir=state_dir, prefix=".state-")`, `flush`, `os.fsync`, `os.replace`, `os.fsync(directory_fd)`.
- **Boot identity (`boot.py`)**:
  - Linux/WSL: `/proc/sys/kernel/random/boot_id`.
  - macOS: `sysctlbyname("kern.bootsessionuuid")`.
  - FreeBSD: `sysctl -n kern.boottime` -> UUIDv5 under `FREEBSD_BOOT_NAMESPACE`.
  - Missing/unreadable boot ID raises `BootIdentityUnavailable` (never mints a random UUID).
- **Recovery (`decide_restart`)**:
  - Missing state on known boot or `new_boot` (`saved.boot_id != boot_id`): applies `on_boot` policy (`"awake"` -> `ready`, `"asleep"` -> `asleep`, `"restore"` -> `saved.stable` if `new_boot`).
  - Same-boot interrupted transition (`interrupted_start`, `interrupted_stop`): reconciles by live `UpstreamObservation` (`"ready" | "absent" | "unknown"`), never blindly repeating the interrupted action.
  - `pending_wake_seconds` on same-boot `ready` observation converts into `WakeHold(pending_wake_seconds, now_ns)`.

---

## 7. Upgrade, User-to-System Handoff, and Rollback Behavior

Authoritative sources: `scripts/install-user.sh`, `scripts/sleepi-system`, `docs/systemd/operations.md`, `docs/setup.md`, `docs/decisions/0015-rust-runtime.md`.

- **User install/upgrade (`scripts/install-user.sh`)**: Re-running refreshes the package in `~/.local/share/sleepi/venv` (`pip install --upgrade` + `--force-reinstall --no-deps`) while preserving `~/.sleepi/config.json` and user-modified files.
- **User-to-system handoff (`docs/setup.md`, `docs/systemd/operations.md`)**: Systemd unit runs as dedicated `sleepi` user with `/etc/sleepi/config.json`, `/var/lib/sleepi` (`StateDirectory`), and `XDG_RUNTIME_DIR=/run/sleepi` (`RuntimeDirectory`). Operators use `sudo -u sleepi env XDG_RUNTIME_DIR=/run/sleepi /usr/local/bin/sleepi-system {tui,dashboard,status,...}`.
- **Rollback (`docs/systemd/operations.md` §"Return to direct access", ADR 0015)**: Disable/stop `sleepi.service` (`systemctl disable --now sleepi.service`), verify listener release (`ss -ltnp`), restore upstream app bind/enablement and client URL, and preserve data directories and readable state snapshots.
