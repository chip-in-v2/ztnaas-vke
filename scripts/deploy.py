#!/usr/bin/env python3
from __future__ import annotations

import json
import logging
import os
import subprocess

try:
    from .common import (
        ROOT,
        TERRAFORM_DIR,
        configure_logging,
        fail_with_message,
        require_environment,
        run,
        terraform_environment,
        terraform_output,
    )
    from .render_ignition import NodeContext, render_all
except ImportError:
    from common import (  # type: ignore[no-redef]
        ROOT,
        TERRAFORM_DIR,
        configure_logging,
        fail_with_message,
        require_environment,
        run,
        terraform_environment,
        terraform_output,
    )
    from render_ignition import NodeContext, render_all  # type: ignore[no-redef]


CONTROL_TARGETS = (
    "random_password.cluster_token",
    "aws_ssm_activation.node",
    "vultr_vpc.cluster",
    "vultr_firewall_group.cluster",
    "vultr_firewall_rule.https_tcp",
    "vultr_firewall_rule.https_udp",
    "vultr_firewall_rule.spn_udp",
    "vultr_container_registry.charts",
)


def desired_node_count(stage: str) -> int:
    return 3 if stage == "production" else 1


def build_node_contexts(
    public_ips: list[str],
    internal_ips: list[str],
    activations: list[dict[str, str]],
) -> list[NodeContext]:
    if not (len(public_ips) == len(internal_ips) == len(activations)):
        raise RuntimeError("Terraform did not report complete node configuration")
    if any(not address for address in public_ips + internal_ips):
        raise RuntimeError("Terraform returned an empty node address")
    return [
        NodeContext(
            index=index,
            public_ip=public_ips[index],
            internal_ip=internal_ips[index],
            activation_id=activations[index]["id"],
            activation_code=activations[index]["code"],
        )
        for index in range(len(public_ips))
    ]


def apply_targets(
    environment: dict[str, str],
    targets: tuple[str, ...],
) -> None:
    command = ["terraform", "apply", "-auto-approve"]
    for target in targets:
        command.extend(["-target", target])
    run(command, cwd=TERRAFORM_DIR, environment=environment)


def replace_initial_node(environment: dict[str, str]) -> None:
    run(
        [
            "terraform",
            "apply",
            "-auto-approve",
            "-replace=vultr_instance.node[0]",
        ],
        cwd=TERRAFORM_DIR,
        environment=environment,
    )


def replace_ssm_activations(
    environment: dict[str, str],
    node_count: int,
) -> None:
    command = [
        "terraform",
        "apply",
        "-auto-approve",
        f"-target=aws_ssm_activation.node",
    ]
    command.extend(
        f"-replace=aws_ssm_activation.node[{index}]"
        for index in range(node_count)
    )
    run(command, cwd=TERRAFORM_DIR, environment=environment)


def main() -> None:
    configure_logging()
    stage = os.environ.get("STAGE", "staging")
    if stage not in {"staging", "production"}:
        raise RuntimeError("STAGE must be either staging or production")

    desired = desired_node_count(stage)
    console_password_hash = os.environ.get("CONSOLE_PASSWORD_HASH", "").strip()
    environment = terraform_environment(
        {"TF_VAR_server_count": str(desired), "TF_VAR_boot_nodes": "false"}
    )
    logging.info("Deploying %d-node %s cluster", desired, stage)
    run(["terraform", "init", "-upgrade"], cwd=TERRAFORM_DIR, environment=environment)

    apply_targets(environment, CONTROL_TARGETS)
    replace_ssm_activations(environment, desired)

    bootstrap_environment = environment | {
        "TF_VAR_server_count": "1",
        "TF_VAR_boot_nodes": "false",
    }
    apply_targets(bootstrap_environment, ("vultr_instance.node[0]",))

    public_ips = terraform_output("node_public_ips", bootstrap_environment)
    internal_ips = terraform_output("node_internal_ips", bootstrap_environment)
    activations = terraform_output("ssm_activations", environment)
    cluster_token = terraform_output("cluster_token", environment)
    if not public_ips or not internal_ips:
        raise RuntimeError("Terraform did not report addresses for the initial node")
    if len(activations) != desired:
        raise RuntimeError(
            f"Expected {desired} SSM activations, received {len(activations)}"
        )

    initial_node = NodeContext(
        index=0,
        public_ip=public_ips[0],
        internal_ip=internal_ips[0],
        activation_id=activations[0]["id"],
        activation_code=activations[0]["code"],
    )
    render_all(
        [initial_node],
        cluster_token=cluster_token,
        stage=stage,
        zone=require_environment("ZONE"),
        aws_region=require_environment("AWS_REGION"),
        console_password_hash=console_password_hash,
    )

    install_environment = bootstrap_environment | {"TF_VAR_boot_nodes": "true"}
    old_node_ids = terraform_output("node_ids", bootstrap_environment)
    replace_initial_node(install_environment)
    public_ips = terraform_output("node_public_ips", install_environment)
    internal_ips = terraform_output("node_internal_ips", install_environment)
    node_ids = terraform_output("node_ids", install_environment)
    if len(node_ids) != 1:
        raise RuntimeError("Terraform did not report the initial node ID")
    if len(public_ips) != 1 or len(internal_ips) != 1:
        raise RuntimeError(
            "Terraform did not report addresses for the replaced initial node"
        )
    if old_node_ids == node_ids:
        raise RuntimeError("Terraform did not replace the initial node")
    logging.info("Initial node replacement completed with ID %s", node_ids[0])

    if desired > 1:
        run(
            ["terraform", "apply", "-auto-approve"],
            cwd=TERRAFORM_DIR,
            environment=environment,
        )
        public_ips = terraform_output("node_public_ips", environment)
        internal_ips = terraform_output("node_internal_ips", environment)
        if len(public_ips) != desired or len(internal_ips) != desired:
            raise RuntimeError(
                "Terraform did not report addresses for every production node"
            )
        if any(not address for address in public_ips + internal_ips):
            raise RuntimeError(
                "Terraform returned an empty address for a production node"
            )

        nodes = build_node_contexts(public_ips, internal_ips, activations)
    else:
        nodes = build_node_contexts(public_ips, internal_ips, activations[:1])

    render_all(
        nodes,
        cluster_token=cluster_token,
        stage=stage,
        zone=require_environment("ZONE"),
        aws_region=require_environment("AWS_REGION"),
        console_password_hash=console_password_hash,
    )

    final_environment = environment | {"TF_VAR_boot_nodes": "true"}
    run(
        ["terraform", "apply", "-auto-approve"],
        cwd=TERRAFORM_DIR,
        environment=final_environment,
    )
    logging.info("Infrastructure deployment completed")
    logging.info("Next: ./scripts/install-infra-apps.py")


if __name__ == "__main__":
    try:
        main()
    except (
        json.JSONDecodeError,
        OSError,
        RuntimeError,
        subprocess.CalledProcessError,
    ) as error:
        fail_with_message(error)
