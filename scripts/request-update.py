#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import subprocess
import time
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
REBOOT_PAUSED_ANNOTATION = (
    "flatcar-linux-update.v1.flatcar-linux.net/reboot-paused"
)
REBOOT_NEEDED_ANNOTATION = (
    "flatcar-linux-update.v1.flatcar-linux.net/reboot-needed"
)
OS_VERSION_LABEL = "flatcar-linux-update.v1.flatcar-linux.net/version"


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


def get_node(name: str, environment: dict[str, str]) -> dict[str, object]:
    return json.loads(
        run(
            ["kubectl", "get", "node", name, "--output", "json"],
            environment=environment,
            capture_output=True,
        ).stdout
    )


def pause_reboot(name: str, environment: dict[str, str], paused: bool) -> None:
    run(
        [
            "kubectl",
            "annotate",
            "node",
            name,
            f"{REBOOT_PAUSED_ANNOTATION}={str(paused).lower()}",
            "--overwrite",
        ],
        environment=environment,
    )


def wait_for_job(name: str, environment: dict[str, str]) -> None:
    run(
        [
            "kubectl",
            "wait",
            "--for=condition=complete",
            f"job/{name}",
            "--namespace=reboot-coordinator",
            "--timeout=15m",
        ],
        environment=environment,
    )


def wait_for_reboot_needed(
    name: str,
    environment: dict[str, str],
    *,
    timeout_seconds: int = 300,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while True:
        node = get_node(name, environment)
        annotations = node["metadata"]["annotations"]  # type: ignore[index]
        if annotations.get(REBOOT_NEEDED_ANNOTATION) == "true":
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Timed out waiting for FLUO to report a reboot needed on {name}"
            )
        time.sleep(3)


def drain_node(name: str, environment: dict[str, str]) -> None:
    run(["kubectl", "cordon", name], environment=environment)
    run(
        [
            "kubectl",
            "drain",
            name,
            "--ignore-daemonsets",
            "--delete-emptydir-data",
            "--grace-period=600",
            "--timeout=15m",
        ],
        environment=environment,
    )


def wait_for_node_update(
    name: str,
    previous_boot_id: str,
    os_version: str,
    k3s_version: str,
    environment: dict[str, str],
    *,
    timeout_seconds: int = 1800,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while True:
        result = subprocess.run(
            ["kubectl", "get", "node", name, "--output", "json"],
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            node = json.loads(result.stdout)
            conditions = node["status"].get("conditions", [])
            ready = any(
                condition.get("type") == "Ready"
                and condition.get("status") == "True"
                for condition in conditions
            )
            node_info = node["status"].get("nodeInfo", {})
            labels = node["metadata"].get("labels", {})
            reboot_completed = (
                ready
                and node_info.get("bootID") != previous_boot_id
                and labels.get(OS_VERSION_LABEL) == os_version
                and node_info.get("kubeletVersion") == k3s_version
            )
            if reboot_completed:
                if node["spec"].get("unschedulable", False):
                    run(["kubectl", "uncordon", name], environment=environment)
                return
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Timed out waiting for node {name} to reboot and become Ready "
                f"on Flatcar {os_version} and k3s {k3s_version}"
            )
        time.sleep(5)


def node_needs_update(
    node: dict[str, object], os_version: str, k3s_version: str
) -> bool:
    labels = node["metadata"]["labels"]  # type: ignore[index]
    node_info = node["status"]["nodeInfo"]  # type: ignore[index]
    return (
        labels.get(OS_VERSION_LABEL) != os_version
        or node_info.get("kubeletVersion") != k3s_version
    )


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
    stage = os.environ.get("STAGE", "staging")
    if stage not in {"staging", "production"}:
        raise RuntimeError("STAGE must be either staging or production")
    template = Environment(
        loader=FileSystemLoader(ROOT / "k8s" / "templates"),
        undefined=StrictUndefined,
        autoescape=False,
    ).get_template("update-job.yaml.j2")
    names = sorted(node_names(environment))
    if stage == "production" and len(names) != 3:
        raise RuntimeError(
            f"Production rolling update requires three nodes; found {len(names)}"
        )
    updated = 0
    for node in names:
        current_node = get_node(node, environment)
        if not node_needs_update(current_node, os_version, k3s_version):
            logging.info("Node %s already matches the requested versions", node)
            continue
        if stage == "production" and current_node["spec"].get(  # type: ignore[index]
            "unschedulable", False
        ):
            raise RuntimeError(
                f"Production update cannot start while node {node} is cordoned"
            )
        name = job_name(node, os_version, k3s_version)
        document = template.render(
            job_name=name,
            node_name=node,
            os_version=os_version,
            k3s_version=k3s_version,
        )
        if stage == "staging":
            apply_job(document, environment)
            updated += 1
            continue

        previous_boot_id = str(
            current_node["status"]["nodeInfo"]["bootID"]  # type: ignore[index]
        )
        pause_reboot(node, environment, True)
        try:
            apply_job(document, environment)
            wait_for_job(name, environment)
            wait_for_reboot_needed(node, environment)
            drain_node(node, environment)
            pause_reboot(node, environment, False)
            wait_for_node_update(
                node,
                previous_boot_id,
                os_version,
                k3s_version,
                environment,
            )
            updated += 1
        except Exception:
            logging.error(
                "Production update stopped for %s; reboot remains paused", node
            )
            pause_reboot(node, environment, True)
            try:
                run(["kubectl", "uncordon", node], environment=environment)
            except subprocess.CalledProcessError:
                logging.exception("Unable to restore node %s to schedulable state", node)
            raise
    print(
        f"Requested updates for {updated} node(s). "
        "Production nodes are updated and rebooted one at a time; "
        "staging reboots directly through FLUO."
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
