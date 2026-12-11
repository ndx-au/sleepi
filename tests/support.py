import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CLI = Path(sys.executable).with_name("sleepi.exe" if os.name == "nt" else "sleepi")


def service_config(service_id):
    return {
        "id": service_id,
        "listen": "127.0.0.1:8080",
        "upstream": "http://127.0.0.1:8081",
        "idle": {
            "probe": {
                "type": "command",
                "argv": [sys.executable, "-c", """print('{"idle_seconds": 0}')"""],
            },
        },
        "start": {
            "argv": [sys.executable, "-c", "raise SystemExit('unexpected start')"]
        },
        "stop": {"argv": [sys.executable, "-c", "raise SystemExit('unexpected stop')"]},
        "ready": {
            "probe": {"type": "http", "url": "http://127.0.0.1:8081/health"},
            "deadline_seconds": 30,
        },
        "on_boot": "restore",
    }


def write_config(root, services, name="sleepi.json"):
    (root / name).write_text(json.dumps({"services": services}), encoding="utf-8")


def fixture_args(args):
    """Point fixture commands at sleepi.json unless they already select a file."""
    if any(arg == "--config" or arg.startswith("--config=") for arg in args):
        return tuple(args)
    return ("--config", "sleepi.json", *args)


def check(root, *args):
    args = fixture_args(args)
    return subprocess.run(
        [CLI, "--check", *args],
        check=False,
        cwd=root,
        capture_output=True,
        text=True,
        timeout=12,
    )


def reports(result):
    return [json.loads(line) for line in result.stdout.splitlines()]


_COMMAND_PROBE = """\
from pathlib import Path
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import time

log, payload, status, delay = sys.argv[1:]
with Path(log).open("ab") as stream:
    stream.write(b"probe\\n")
time.sleep(float(delay))
print(payload)
raise SystemExit(int(status))
"""


def command_probe(log, payload, *, status=0, delay=0):
    return {
        "type": "command",
        "argv": [
            sys.executable,
            "-c",
            _COMMAND_PROBE,
            str(log),
            payload,
            str(status),
            str(delay),
        ],
    }


class ProbeServer:
    def __init__(self):
        self.requests = []
        self.status = 200
        self.body = b'{"idle_seconds": 0}'
        self.delay = 0
        self.chunk_delay = 0

    def __enter__(self):
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                fixture.requests.append(self.path)
                status, body = fixture.status, fixture.body
                delay, chunk_delay = fixture.delay, fixture.chunk_delay
                time.sleep(delay)
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(body)))
                    if status == 302:
                        self.send_header("Location", "/redirected")
                    self.end_headers()
                    if chunk_delay:
                        for byte in body:
                            self.wfile.write(bytes([byte]))
                            time.sleep(chunk_delay)
                    else:
                        self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, format, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    @property
    def probe(self):
        host, port = self.server.server_address
        return {"type": "http", "url": f"http://{host}:{port}/idle"}
