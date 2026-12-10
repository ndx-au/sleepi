import json
import os
import subprocess
import sys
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


def check(root, *args):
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
