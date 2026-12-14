"""Optional command adapter for pre-created, single-replica Compose groups."""

import argparse
import fcntl
import json
import re
import subprocess
import sys
import time
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate field {key}")
        result[key] = value
    return result


def output(*args, timeout=10):
    return subprocess.run(
        args, stdout=subprocess.PIPE, timeout=timeout, check=True
    ).stdout


def validate(plan):
    require(re.fullmatch("[a-z0-9][a-z0-9_-]*", plan["project"]), "invalid project")
    require(plan["alternate_routes"] == [], "alternate routes must be removed")
    require(plan["schedules"] == [], "independent producers must be removed")
    require(plan["exclusive_ingress"] is True, "confirm all work enters via Sleepi")
    require(
        type(plan["after_seconds"]) is int and plan["after_seconds"] > 0,
        "invalid threshold",
    )
    probe = plan["activity"]
    require(
        isinstance(probe, list)
        and probe
        and all(isinstance(arg, str) for arg in probe)
        and Path(probe[0]).is_absolute(),
        "supply an absolute activity command",
    )
    require(type(plan["port"]) is int and 1 <= plan["port"] <= 65535, "invalid port")
    members = plan["members"]
    roles = [spec["role"] for spec in members.values()]
    require(roles.count("app") == 1 and "worker" in roles, "need one app and a worker")
    order = []
    visiting = set()

    def visit(name):
        if name in order:
            return
        require(
            name in members and name not in visiting, "unknown or cyclic dependency"
        )
        visiting.add(name)
        spec = members[name]
        require(set(spec) == {"role", "needs"}, "ambiguous role or dependencies")
        role = spec["role"]
        require(
            role in ("app", "worker", "dependency", "shared", "peer"),
            "unknown ownership",
        )
        require(re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]*", name), "invalid service")
        deps = spec["needs"]
        require(
            isinstance(deps, list) and len(set(deps)) == len(deps),
            "invalid dependencies",
        )
        for dep in deps:
            visit(dep)
            parent = members[dep]["role"]
            if role in ("peer", "shared"):
                require(
                    parent in ("shared", "peer"),
                    "an excluded service needs an owned member",
                )
            else:
                require(parent not in ("app", "peer"), "invalid upstream dependency")
        order.append(name)
        visiting.remove(name)

    for name in members:
        visit(name)
    owned = [name for name in order if members[name]["role"] not in ("shared", "peer")]
    # Admit traffic last, close the frontend before shutting down workers.
    app = next(name for name in owned if members[name]["role"] == "app")
    owned.remove(app)
    return owned + [app]


def inspect(plan):
    """Confirm the complete ownership boundary and return immutable action targets."""
    project = plan["project"]
    ids = (
        output(
            "docker",
            "ps",
            "-aq",
            "--no-trunc",
            "--filter",
            f"label=com.docker.compose.project={project}",
        )
        .decode()
        .split()
    )
    require(
        ids and all(re.fullmatch("[0-9a-f]{64}", item) for item in ids),
        "missing project",
    )
    containers = json.loads(output("docker", "inspect", "--type", "container", *ids))
    members = plan["members"]
    found = {}
    for container in containers:
        labels = container["Config"]["Labels"]
        name = labels["com.docker.compose.service"]
        require(
            labels["com.docker.compose.project"] == project
            and labels.get("com.docker.compose.oneoff", "").lower() == "false"
            and name in members
            and name not in found
            and container["Id"] in ids,
            "ambiguous project membership",
        )
        spec = members[name]
        role = spec["role"]
        require(labels.get("io.sleepi.role") == role, f"{name}: ownership changed")
        edges = labels.get("com.docker.compose.depends_on", "")
        require(
            {edge.split(":")[0] for edge in edges.split(",") if edge}
            == set(spec["needs"]),
            f"{name}: dependency mismatch",
        )
        if role not in ("shared", "peer"):
            host = container["HostConfig"]
            require(
                host["RestartPolicy"]["Name"] == "no" and not host["AutoRemove"],
                f"{name}: incompatible restart or removal policy",
            )
            require(
                not host["PublishAllPorts"] and host["NetworkMode"] != "host",
                f"{name}: unreviewed exposure",
            )
            ports = [
                binding
                for entries in (host["PortBindings"] or {}).values()
                for binding in entries
            ]
            if role == "app":
                require(
                    len(ports) == 1
                    and ports[0]["HostIp"] == "127.0.0.1"
                    and ports[0]["HostPort"] == str(plan["port"]),
                    "unexpected frontend binding",
                )
            else:
                require(not ports, f"{name}: unexpected published port")
            require(
                container["Config"].get("Healthcheck", {}).get("Test", ["NONE"])[0]
                in ("CMD", "CMD-SHELL"),
                f"{name}: missing health check",
            )
        found[name] = container
    require(
        set(found) == set(members) and len(ids) == len(found), "incomplete inventory"
    )
    return found


def status(container):
    state = container["State"]
    if state["Status"] == "running":
        return state.get("Health", {}).get("Status", "unverified")
    return state["Status"]


def activity(plan, order):
    # One application snapshot must account for every owned member and queue.
    before = time.time()
    sample = json.loads(output(*plan["activity"], timeout=5), object_pairs_hook=unique)
    stamp = sample["observed_at"]
    require(
        type(stamp) in (int, float) and before - 1 <= stamp <= time.time() <= stamp + 5,
        "stale activity",
    )
    idle = sample["idle_seconds"]
    require(
        set(idle) == set(order)
        and all(type(n) is int and n >= 0 for n in idle.values()),
        "incomplete activity",
    )
    return min(idle.values())


def run(plan, action):
    order = validate(plan)
    inventory = inspect(plan)
    targets = {name: c["Id"] for name, c in inventory.items()}

    def refresh():
        current = inspect(plan)
        require(
            targets == {name: c["Id"] for name, c in current.items()},
            "containers changed during transition",
        )
        return current

    def check_ready(items):
        for name in items:
            require(
                status(inventory[name]) == "healthy",
                f"{name}: {status(inventory[name])}",
            )

    required = set(order).union(*(plan["members"][name]["needs"] for name in order))
    inactive = {"created", "exited"}
    if action == "status":
        print(json.dumps({name: status(c) for name, c in inventory.items()}))
    elif action == "absent":
        require(
            all(status(inventory[name]) in inactive for name in order),
            "group not fully stopped",
        )
    elif action == "start":
        for index, name in enumerate(order):
            check_ready(required.difference(order))
            check_ready(order[:index])
            if status(inventory[name]) in inactive:
                output("docker", "start", targets[name], timeout=30)
            limit = time.monotonic() + 30
            while True:
                inventory = refresh()
                state = status(inventory[name])
                if state == "healthy":
                    break
                require(
                    state == "starting" and time.monotonic() < limit, f"{name}: {state}"
                )
                time.sleep(0.25)
        check_ready(required)
    else:
        check_ready(required)
        if action == "idle":
            print(json.dumps({"idle_seconds": activity(plan, order)}))
        elif action == "stop":
            require(activity(plan, order) >= plan["after_seconds"], "group still busy")
            for index in reversed(range(len(order))):
                name = order[index]
                check_ready(required.difference(order[index + 1 :]))
                # No kill deadline. A slow graceful exit may leave recovery pending.
                output("docker", "stop", "--timeout", "-1", targets[name], timeout=60)
                inventory = refresh()
                require(
                    status(inventory[name]) in inactive, f"{name}: shutdown incomplete"
                )
            require(
                all(status(inventory[name]) in inactive for name in order),
                "group changed during shutdown",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument(
        "action", choices=("status", "ready", "absent", "idle", "start", "stop")
    )
    args = parser.parse_args()
    try:
        with args.plan.open() as stream:
            exclusive = args.action in ("start", "stop")
            fcntl.flock(
                stream, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
            )
            run(json.load(stream, object_pairs_hook=unique), args.action)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        RecursionError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"Compose {args.action} failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
