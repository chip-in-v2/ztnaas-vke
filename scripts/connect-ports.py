#!/usr/bin/env python3
from __future__ import annotations

import logging
import os
import signal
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


def main() -> None:
    configure_logging()
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    if PID_FILE.exists():
        pid = int(PID_FILE.read_text(encoding="ascii").strip())
        if process_exists(pid):
            logging.warning("SSM port forwarding is already running (PID %d)", pid)
            return
        PID_FILE.unlink()

    require_command("aws")
    require_command("session-manager-plugin")
    environment = assume_role_environment()
    instance_id = ""
    for attempt in range(60):
        try:
            instance_id = resolve_ssm_instance_id(environment)
            break
        except RuntimeError:
            logging.info("Waiting for the SSM agent to become online (%d/60)", attempt + 1)
            time.sleep(10)
    if not instance_id:
        raise RuntimeError("Timed out waiting for the SSM agent to become online")
    with LOG_FILE.open("ab", buffering=0) as log:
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
    time.sleep(2)
    if process.poll() is not None:
        raise RuntimeError(
            f"SSM port forwarding exited with code {process.returncode}; "
            f"see {LOG_FILE}"
        )
    PID_FILE.write_text(f"{process.pid}\n", encoding="ascii")
    PID_FILE.chmod(0o600)
    logging.info("SSM port forwarding started with PID %d", process.pid)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError, ValueError) as error:
        fail_with_message(error)
