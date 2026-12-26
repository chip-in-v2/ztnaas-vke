#!/usr/bin/env python3
from __future__ import annotations

import logging
import os
import signal
import socket
import ssl
import subprocess
import time
from pathlib import Path

try:
    from .common import (
        assume_role_environment,
        configure_logging,
        fail_with_message,
        require_command,
        resolve_ssm_instance_id,
    )
except ImportError:
    from common import (  # type: ignore[no-redef]
        assume_role_environment,
        configure_logging,
        fail_with_message,
        require_command,
        resolve_ssm_instance_id,
    )


STATE_DIR = Path.home() / ".ssm-agent"
PID_FILE = STATE_DIR / "port-forward-pid"
LOG_FILE = STATE_DIR / "port-forward.log"


def process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kubernetes_api_is_ready() -> bool:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection(("127.0.0.1", 6443), timeout=3) as connection:
            with context.wrap_socket(connection, server_hostname="127.0.0.1"):
                return True
    except OSError:
        return False


def process_group_exists(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def stop_stale_process(pid: int) -> None:
    if not process_group_exists(pid):
        return
    os.killpg(pid, signal.SIGTERM)
    for _ in range(10):
        if not process_group_exists(pid):
            return
        time.sleep(0.5)
    logging.warning("SSM process group %d did not stop after SIGTERM", pid)
    os.killpg(pid, signal.SIGKILL)


def wait_for_kubernetes_api(
    process: subprocess.Popen[bytes], timeout_seconds: int = 30
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"SSM port forwarding exited with code {process.returncode}; "
                f"see {LOG_FILE}"
            )
        if kubernetes_api_is_ready():
            return
        time.sleep(0.5)
    stop_stale_process(process.pid)
    PID_FILE.unlink(missing_ok=True)
    raise RuntimeError(
        "SSM port forwarding did not make the Kubernetes API ready within "
        f"{timeout_seconds} seconds; see {LOG_FILE}"
    )


def session_start_error_since(offset: int) -> str:
    with LOG_FILE.open("rb") as log:
        log.seek(offset)
        return log.read().decode("utf-8", errors="replace")


def start_port_forward(
    environment: dict[str, str],
    *,
    attempts: int = 60,
    delay_seconds: int = 10,
) -> subprocess.Popen[bytes]:
    for attempt in range(attempts):
        try:
            instance_id = resolve_ssm_instance_id(environment)
        except RuntimeError:
            logging.info(
                "Waiting for the SSM agent to become online (%d/%d)",
                attempt + 1,
                attempts,
            )
            time.sleep(delay_seconds)
            continue

        with LOG_FILE.open("ab", buffering=0) as log:
            log_offset = log.tell()
            process = subprocess.Popen(
                [
                    "aws",
                    "ssm",
                    "start-session",
                    "--target",
                    instance_id,
                    "--document-name",
                    "AWS-StartPortForwardingSession",
                    "--parameters",
                    '{"portNumber":["6443"],"localPortNumber":["6443"]}',
                ],
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        try:
            wait_for_kubernetes_api(process)
            return process
        except RuntimeError:
            if process.poll() is None:
                raise
            session_error = session_start_error_since(log_offset)
            transient = any(
                marker in session_error
                for marker in (
                    "TargetNotConnected",
                    "Unable to establish session connection",
                )
            )
            if not transient:
                raise
            logging.warning(
                "SSM agent disconnected before the tunnel was established; "
                "retrying (%d/%d)",
                attempt + 1,
                attempts,
            )
            PID_FILE.unlink(missing_ok=True)
            time.sleep(delay_seconds)
    raise RuntimeError(
        f"Timed out waiting for the SSM agent to accept a port-forward session; "
        f"see {LOG_FILE}"
    )


def main() -> None:
    configure_logging()
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    if PID_FILE.exists():
        pid = int(PID_FILE.read_text(encoding="ascii").strip())
        if process_exists(pid) and kubernetes_api_is_ready():
            logging.warning("SSM port forwarding is already running (PID %d)", pid)
            return
        if process_exists(pid):
            logging.warning("Restarting stale SSM port forwarding (PID %d)", pid)
            stop_stale_process(pid)
        PID_FILE.unlink()

    require_command("aws")
    require_command("session-manager-plugin")
    has_assumed_role = all(
        os.environ.get(name)
        for name in (
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_SESSION_TOKEN",
        )
    )
    environment = os.environ.copy() if has_assumed_role else assume_role_environment()
    process = start_port_forward(environment)
    PID_FILE.write_text(f"{process.pid}\n", encoding="ascii")
    PID_FILE.chmod(0o600)
    logging.info("SSM port forwarding started with PID %d", process.pid)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError, ValueError) as error:
        fail_with_message(error)
