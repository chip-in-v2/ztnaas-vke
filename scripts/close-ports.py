#!/usr/bin/env python3
from __future__ import annotations

import logging
import os
import signal
from pathlib import Path

try:
    from .common import configure_logging, fail_with_message
except ImportError:
    from common import configure_logging, fail_with_message  # type: ignore[no-redef]


PID_FILE = Path.home() / ".ssm-agent" / "port-forward-pid"


def main() -> None:
    configure_logging()
    if not PID_FILE.exists():
        logging.info("No active SSM port forwarding state was found")
        return
    pid = int(PID_FILE.read_text(encoding="ascii").strip())
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        logging.warning("SSM process %d no longer exists", pid)
    finally:
        PID_FILE.unlink(missing_ok=True)
    logging.info("Stopped SSM port forwarding PID %d", pid)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        fail_with_message(error)
