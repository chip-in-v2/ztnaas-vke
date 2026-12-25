#!/usr/bin/env python3
from __future__ import annotations

import json
import logging
import os
import signal
import socket
import subprocess
import time
from pathlib import Path
from typing import TypedDict

try:
    from .common import ROOT, configure_logging, fail_with_message, require_command, run
except ImportError:
    from common import (  # type: ignore[no-redef]
        ROOT,
        configure_logging,
        fail_with_message,
        require_command,
        run,
    )


STATE_DIR = Path.home() / ".ssm-agent"
STATE_FILE = STATE_DIR / "console-port-forwards.json"
FORWARDS = (
    ("argocd", "argocd", "service/argocd-server", 8080, 80),
    ("grafana", "observability", "service/grafana", 3000, 80),
)


class ForwardState(TypedDict):
    name: str
    pid: int
    local_port: int
    log_file: str


def process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def port_is_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def read_state() -> list[ForwardState]:
    if not STATE_FILE.exists():
        return []
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    if not isinstance(state, list):
        raise RuntimeError(f"Invalid console port-forward state in {STATE_FILE}")
    return state


def stop_process(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    for _ in range(10):
        if not process_exists(pid):
            return
        time.sleep(0.5)
    logging.warning("Console port-forward process %d did not stop after SIGTERM", pid)


def stop_existing(state: list[ForwardState]) -> None:
    for forward in state:
        if process_exists(forward["pid"]):
            stop_process(forward["pid"])
    STATE_FILE.unlink(missing_ok=True)


def existing_forwards_are_healthy(state: list[ForwardState]) -> bool:
    expected_ports = {local_port for _, _, _, local_port, _ in FORWARDS}
    return (
        len(state) == len(expected_ports)
        and {forward["local_port"] for forward in state} == expected_ports
        and all(
            process_exists(forward["pid"])
            and port_is_open(forward["local_port"])
            for forward in state
        )
    )


def start_forward(
    name: str,
    namespace: str,
    resource: str,
    local_port: int,
    remote_port: int,
) -> ForwardState:
    log_file = STATE_DIR / f"console-{name}.log"
    with log_file.open("ab", buffering=0) as log:
        process = subprocess.Popen(
            [
                "kubectl",
                "port-forward",
                "--namespace",
                namespace,
                resource,
                f"{local_port}:{remote_port}",
                "--address",
                "127.0.0.1",
            ],
            env=os.environ.copy(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    time.sleep(2)
    if process.poll() is not None:
        raise RuntimeError(
            f"{name} port forwarding exited with code {process.returncode}; "
            f"see {log_file}"
        )
    if not port_is_open(local_port):
        stop_process(process.pid)
        raise RuntimeError(
            f"{name} did not open local port {local_port}; see {log_file}"
        )
    return {
        "name": name,
        "pid": process.pid,
        "local_port": local_port,
        "log_file": str(log_file),
    }


def main() -> None:
    configure_logging()
    require_command("kubectl")
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    state = read_state()
    if existing_forwards_are_healthy(state):
        logging.warning(
            "Console port forwarding is already running on ports 8080 and 3000"
        )
        return
    stop_existing(state)

    run(["python3", str(ROOT / "scripts" / "connect-ports.py")])
    started: list[ForwardState] = []
    try:
        for forward in FORWARDS:
            started.append(start_forward(*forward))
    except Exception:
        for forward in started:
            stop_process(forward["pid"])
        raise

    STATE_FILE.write_text(
        json.dumps(started, indent=2) + "\n",
        encoding="utf-8",
    )
    STATE_FILE.chmod(0o600)
    logging.info("Argo CD: http://localhost:8080")
    logging.info("Grafana: http://localhost:3000")
    logging.info(
        "Codespaces should detect both ports in the Ports view; keep their visibility private"
    )


if __name__ == "__main__":
    try:
        main()
    except (
        json.JSONDecodeError,
        OSError,
        RuntimeError,
        subprocess.CalledProcessError,
        ValueError,
    ) as error:
        fail_with_message(error)
