#!/usr/bin/env python3
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

try:
    from .common import RENDERED_DIR, ROOT, require_command
except ImportError:
    from common import RENDERED_DIR, ROOT, require_command  # type: ignore[no-redef]


TEMPLATE_DIR = ROOT / "terraform" / "templates"
TEMPLATE_NAME = "flatcar.bu.yaml.j2"
K3S_SYSEXT_URL = (
    "https://github.com/flatcar/sysext-bakery/releases/download/"
    "k3s-v1.37.4%2Bk3s1/k3s-v1.37.4%2Bk3s1-x86-64.raw"
)
K3S_SYSEXT_SHA256 = (
    "76844e259cbf636ef9dfe74bf738e4e076cd4b883fae6f24c75793de82317da7"
)


@dataclass(frozen=True)
class NodeContext:
    index: int
    public_ip: str
    internal_ip: str
    activation_id: str
    activation_code: str


def render_butane(
    node: NodeContext,
    *,
    init_ip: str,
    cluster_token: str,
    node_count: int,
    stage: str,
    zone: str,
    aws_region: str,
    console_password_hash: str = "",
) -> str:
    if console_password_hash and not re.fullmatch(
        r"\$6\$[./A-Za-z0-9$=]+",
        console_password_hash,
    ):
        raise RuntimeError(
            "CONSOLE_PASSWORD_HASH must be a SHA-512-crypt password hash"
        )
    environment = Environment(
        loader=FileSystemLoader(TEMPLATE_DIR),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )
    context: dict[str, Any] = {
        "hostname": f"ztnaas-{stage}-{node.index + 1}",
        "server_is_init": node.index == 0,
        "init_ip": init_ip,
        "public_ip": node.public_ip,
        "internal_ip": node.internal_ip,
        "cluster_token": cluster_token,
        "node_count": node_count,
        "stage": stage,
        "zone": zone,
        "aws_region": aws_region,
        "console_password_hash": console_password_hash,
        "ssm_activation_id": node.activation_id,
        "ssm_activation_code": node.activation_code,
        "k3s_sysext_url": K3S_SYSEXT_URL,
        "k3s_sysext_sha256": K3S_SYSEXT_SHA256,
    }
    return environment.get_template(TEMPLATE_NAME).render(**context)


def transpile_butane(contents: str, output: Path) -> None:
    require_command("butane")
    result = subprocess.run(
        ["butane", "--pretty", "--strict"],
        input=contents,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"Butane validation failed: {result.stderr.strip()}")
    output.write_text(result.stdout, encoding="utf-8")
    output.chmod(0o600)


def render_all(
    nodes: list[NodeContext],
    *,
    cluster_token: str,
    stage: str,
    zone: str,
    aws_region: str,
    console_password_hash: str = "",
) -> list[Path]:
    if not nodes:
        raise RuntimeError("At least one node is required")
    if not 0 <= len(nodes) <= 3:
        raise RuntimeError("This deployment supports between one and three nodes")

    RENDERED_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    rendered: list[Path] = []
    for node in nodes:
        butane = render_butane(
            node,
            init_ip=nodes[0].internal_ip,
            cluster_token=cluster_token,
            node_count=len(nodes),
            stage=stage,
            zone=zone,
            aws_region=aws_region,
            console_password_hash=console_password_hash,
        )
        output = RENDERED_DIR / f"ignition-{node.index + 1}.json"
        transpile_butane(butane, output)
        rendered.append(output)
        logging.info("Rendered %s", output)
    return rendered


def render_context_from_environment() -> dict[str, str]:
    required = ("STAGE", "ZONE", "AWS_REGION")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise RuntimeError(
            f"Missing required environment variables: {', '.join(missing)}"
        )
    return {name: os.environ[name] for name in required}


if __name__ == "__main__":
    raise SystemExit(
        "Use scripts/deploy.py; activation credentials and node addresses are "
        "resolved from Terraform without being written to a command line."
    )
