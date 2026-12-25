#!/usr/bin/env python3
from __future__ import annotations

import json
import logging
import os
import signal
from pathlib import Path

try:
    from .common import configure_logging, fail_with_message
except ImportError:
    from common import configure_logging, fail_with_message  # type: ignore[no-redef]


STATE_DIR = Path.home() / ".ssm-agent"
PID_FILE = STATE_DIR / "port-forward-pid"
CONSOLE_STATE_FILE = STATE_DIR / "console-port-forwards.json"


def stop_ssm_port_forward(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGTERM)
        logging.info("Stopped SSM port forwarding process group %d", pid)
    except ProcessLookupError:
        logging.warning("SSM process group %d no longer exists", pid)


def stop_console_port_forwards() -> None:
    if not CONSOLE_STATE_FILE.exists():
        return
    try:
        state = json.loads(CONSOLE_STATE_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        logging.warning("Ignoring invalid console port-forward state")
        CONSOLE_STATE_FILE.unlink(missing_ok=True)
        return
    for forward in state:
        pid = int(forward["pid"])
        try:
            os.kill(pid, signal.SIGTERM)
            logging.info("Stopped %s port forwarding PID %d", forward["name"], pid)
        except ProcessLookupError:
            logging.warning("Console port-forward process %d no longer exists", pid)
    CONSOLE_STATE_FILE.unlink(missing_ok=True)


def main() -> None:
    configure_logging()
    stop_console_port_forwards()
    if not PID_FILE.exists():
        logging.info("No active SSM port forwarding state was found")
        return
    pid = int(PID_FILE.read_text(encoding="ascii").strip())
    try:
        stop_ssm_port_forward(pid)
    finally:
        PID_FILE.unlink(missing_ok=True)
    logging.info("Stopped SSM port forwarding PID %d", pid)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        fail_with_message(error)
