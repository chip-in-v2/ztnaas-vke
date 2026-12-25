#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import re
import subprocess
from pathlib import Path

import yaml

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


KUBECONFIG = Path.home() / ".kube" / "config"
KUBERNETES_NAME = re.compile(r"^[a-z0-9](?:[-a-z0-9.]{0,251}[a-z0-9])?$")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Issue an SPN client certificate with the step-ca JWK provisioner."
    )
    parser.add_argument(
        "--name",
        required=True,
        help="Certificate resource name, for example provider-www",
    )
    parser.add_argument(
        "--common-name",
        required=True,
        help="Certificate identity allowed by the step-ca provisioner",
    )
    parser.add_argument(
        "--secret-name",
        help="Output Secret name; defaults to <name>-tls",
    )
    return parser.parse_args()


def validate_name(value: str, label: str) -> str:
    if not KUBERNETES_NAME.fullmatch(value):
        raise ValueError(f"Invalid {label}: {value}")
    return value


def certificate_document(name: str, common_name: str, secret_name: str) -> dict:
    return {
        "apiVersion": "cert-manager.io/v1",
        "kind": "Certificate",
        "metadata": {"name": name, "namespace": "spn"},
        "spec": {
            "secretName": secret_name,
            "commonName": common_name,
            "dnsNames": [common_name],
            "usages": ["client auth"],
            "issuerRef": {
                "group": "certmanager.step.sm",
                "kind": "StepIssuer",
                "name": "step-issuer",
            },
        },
    }


def main() -> None:
    configure_logging()
    arguments = parse_args()
    name = validate_name(arguments.name, "certificate name")
    secret_name = validate_name(arguments.secret_name or f"{name}-tls", "secret name")
    common_name = arguments.common_name.strip()
    if not common_name or "/" in common_name:
        raise ValueError("Invalid certificate common name")
    if not KUBECONFIG.is_file():
        raise RuntimeError(
            f"kubeconfig does not exist at {KUBECONFIG}; "
            "run install-infra-apps.py first"
        )
    require_command("kubectl")
    run(["python3", str(ROOT / "scripts" / "connect-ports.py")])
    environment = os.environ.copy()
    environment["KUBECONFIG"] = str(KUBECONFIG)
    document = yaml.safe_dump(
        certificate_document(name, common_name, secret_name),
        sort_keys=False,
    )
    result = subprocess.run(
        ["kubectl", "apply", "-f", "-"],
        input=document,
        text=True,
        capture_output=True,
        env=environment,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"Unable to create Certificate: {result.stderr.strip()}")
    run(
        [
            "kubectl",
            "wait",
            "--for=condition=Ready",
            f"certificate/{name}",
            "--namespace=spn",
            "--timeout=10m",
        ],
        environment=environment,
    )
    print(f"Client certificate Secret is ready: spn/{secret_name}")


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        RuntimeError,
        subprocess.CalledProcessError,
        ValueError,
    ) as error:
        fail_with_message(error)
