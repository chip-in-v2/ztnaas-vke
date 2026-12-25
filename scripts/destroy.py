#!/usr/bin/env python3
from __future__ import annotations

import shutil
import subprocess

try:
    from .common import (
        RENDERED_DIR,
        ROOT,
        TERRAFORM_DIR,
        configure_logging,
        fail_with_message,
        run,
        terraform_environment,
    )
except ImportError:
    from common import (  # type: ignore[no-redef]
        RENDERED_DIR,
        ROOT,
        TERRAFORM_DIR,
        configure_logging,
        fail_with_message,
        run,
        terraform_environment,
    )


def main() -> None:
    configure_logging()
    run(["python3", str(ROOT / "scripts" / "close-ports.py")])
    environment = terraform_environment()
    run(
        ["terraform", "destroy", "-auto-approve"],
        cwd=TERRAFORM_DIR,
        environment=environment,
    )
    shutil.rmtree(RENDERED_DIR, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        fail_with_message(error)
