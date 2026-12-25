#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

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


OS_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
K3S_VERSION = re.compile(r"^v\d+\.\d+\.\d+\+k3s\d+$")
KUBECONFIG = Path.home() / ".kube" / "config"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Stage an OS and k3s sysext update on every node via Kubernetes Jobs."
    )
    parser.add_argument(
        "--os-version",
        required=True,
        help="Exact Flatcar Container Linux version, for example 4459.2.1",
    )
    parser.add_argument(
        "--k3s-version",
        required=True,
        help="Exact k3s sysext release, for example v1.37.4+k3s1",
    )
    return parser.parse_args()


def validate_version(value: str, expression: re.Pattern[str], name: str) -> str:
    if not expression.fullmatch(value):
        raise ValueError(f"Invalid {name}: {value}")
    return value


def node_names(environment: dict[str, str]) -> list[str]:
    result = run(
        ["kubectl", "get", "nodes", "-o", "json"],
        environment=environment,
        capture_output=True,
    )
    names = [
        item["metadata"]["name"]
        for item in json.loads(result.stdout).get("items", [])
    ]
    if not names:
        raise RuntimeError("The cluster does not contain any nodes")
    return names


def job_name(node: str, os_version: str, k3s_version: str) -> str:
    digest = hashlib.sha256(f"{node}:{os_version}:{k3s_version}".encode()).hexdigest()[:8]
    node_slug = re.sub(r"[^a-z0-9-]", "-", node.lower()).strip("-")[:35]
    return f"flatcar-update-{node_slug}-{digest}"


def apply_job(document: str, environment: dict[str, str]) -> None:
    result = subprocess.run(
        ["kubectl", "apply", "-f", "-"],
        input=document,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"Unable to create update Job: {result.stderr.strip()}")
    print(result.stdout.strip())


def main() -> None:
    configure_logging()
    arguments = parse_args()
    os_version = validate_version(arguments.os_version, OS_VERSION, "OS version")
    k3s_version = validate_version(
        arguments.k3s_version, K3S_VERSION, "k3s version"
    )
    if not KUBECONFIG.is_file():
        raise RuntimeError(
            f"kubeconfig does not exist at {KUBECONFIG}; "
            "run install-infra-apps.py first"
        )
    require_command("kubectl")
    run(["python3", str(ROOT / "scripts" / "connect-ports.py")])
    environment = os.environ.copy()
    environment["KUBECONFIG"] = str(KUBECONFIG)
    template = Environment(
        loader=FileSystemLoader(ROOT / "k8s" / "templates"),
        undefined=StrictUndefined,
        autoescape=False,
    ).get_template("update-job.yaml.j2")
    names = node_names(environment)
    for node in names:
        document = template.render(
            job_name=job_name(node, os_version, k3s_version),
            node_name=node,
            os_version=os_version,
            k3s_version=k3s_version,
        )
        apply_job(document, environment)
    print(
        f"Created {len(names)} update Job(s). FLUO will drain and reboot "
        "the nodes one at a time."
    )


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        RuntimeError,
        subprocess.CalledProcessError,
        ValueError,
        json.JSONDecodeError,
    ) as error:
        fail_with_message(error)
