#!/usr/bin/env python3
from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

try:
    from .common import (
        RENDERED_DIR,
        ROOT,
        assume_role_environment,
        configure_logging,
        fail_with_message,
        require_command,
        require_environment,
        resolve_ssm_instance_id,
        run,
    )
except ImportError:
    from common import (  # type: ignore[no-redef]
        RENDERED_DIR,
        ROOT,
        assume_role_environment,
        configure_logging,
        fail_with_message,
        require_command,
        require_environment,
        resolve_ssm_instance_id,
        run,
    )


KUBECONFIG = Path.home() / ".kube" / "config"
ARGOCD_CHART_VERSION = "10.20.12"
CILIUM_CHART_VERSION = "1.20.6"
GATEWAY_API_VERSION = "v1.7.1"


def fetch_kubeconfig(aws_environment: dict[str, str]) -> None:
    require_command("aws")
    instance_id = resolve_ssm_instance_id(aws_environment)
    command = run(
        [
            "aws",
            "ssm",
            "send-command",
            "--instance-ids",
            instance_id,
            "--document-name",
            "AWS-RunShellScript",
            "--parameters",
            '{"commands":["cat /etc/rancher/k3s/k3s.yaml"]}',
            "--output",
            "json",
        ],
        environment=aws_environment,
        capture_output=True,
    )
    command_id = json.loads(command.stdout)["Command"]["CommandId"]
    for _ in range(40):
        result = subprocess.run(
            [
                "aws",
                "ssm",
                "get-command-invocation",
                "--command-id",
                command_id,
                "--instance-id",
                instance_id,
                "--output",
                "json",
            ],
            env=aws_environment,
            text=True,
            capture_output=True,
            check=False,
        )
        payload = json.loads(result.stdout or "{}")
        status = payload.get("Status", "")
        if status == "Success":
            kubeconfig = payload.get("StandardOutputContent", "").strip()
            if not kubeconfig:
                raise RuntimeError("SSM returned an empty kubeconfig")
            KUBECONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            KUBECONFIG.write_text(kubeconfig + "\n", encoding="utf-8")
            KUBECONFIG.chmod(0o600)
            logging.info("Wrote kubeconfig to %s", KUBECONFIG)
            return
        if status in {"Cancelled", "Failed", "TimedOut", "Undeliverable"}:
            raise RuntimeError(
                f"Unable to fetch kubeconfig through SSM: "
                f"{payload.get('StandardErrorContent') or status}"
            )
        time.sleep(3)
    raise RuntimeError("Timed out waiting for the SSM kubeconfig command")


def kubectl_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["KUBECONFIG"] = str(KUBECONFIG)
    return environment


def ensure_namespace(name: str, environment: dict[str, str]) -> None:
    output = subprocess.run(
        ["kubectl", "create", "namespace", name, "--dry-run=client", "-o", "yaml"],
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    apply_yaml(output, environment)


def apply_yaml(document: str, environment: dict[str, str]) -> None:
    result = subprocess.run(
        ["kubectl", "apply", "-f", "-"],
        input=document,
        text=True,
        env=environment,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"kubectl apply failed: {result.stderr.strip()}")
    logging.info("%s", result.stdout.strip())


def create_secret(
    name: str,
    namespace: str,
    values: dict[str, str],
    environment: dict[str, str],
) -> None:
    secret = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name, "namespace": namespace},
        "type": "Opaque",
        "stringData": values,
    }
    apply_yaml(yaml.safe_dump(secret, sort_keys=False), environment)


def install_cilium(environment: dict[str, str]) -> None:
    existing_release = subprocess.run(
        ["helm", "status", "cilium", "--namespace", "kube-system"],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    if existing_release.returncode == 0:
        logging.info("Cilium Helm release already exists; Argo CD manages it")
        return

    run(
        [
            "kubectl",
            "apply",
            "--server-side",
            "--force-conflicts",
            "--filename",
            "https://github.com/kubernetes-sigs/gateway-api/releases/download/"
            f"{GATEWAY_API_VERSION}/standard-install.yaml",
        ],
        environment=environment,
    )
    run(
        ["helm", "repo", "add", "cilium", "https://helm.cilium.io/", "--force-update"],
        environment=environment,
    )
    run(
        [
            "helm",
            "upgrade",
            "--install",
            "cilium",
            "cilium/cilium",
            "--version",
            CILIUM_CHART_VERSION,
            "--namespace",
            "kube-system",
            "--values",
            str(ROOT / "argocd" / "values" / "cilium.yaml"),
            "--wait",
            "--timeout",
            "10m",
        ],
        environment=environment,
    )


def install_argocd(environment: dict[str, str]) -> None:
    run(
        ["helm", "repo", "add", "argo", "https://argoproj.github.io/argo-helm", "--force-update"],
        environment=environment,
    )
    run(
        [
            "helm",
            "upgrade",
            "--install",
            "argocd",
            "argo/argo-cd",
            "--version",
            ARGOCD_CHART_VERSION,
            "--namespace",
            "argocd",
            "--create-namespace",
            "--values",
            str(ROOT / "argocd" / "bootstrap" / "argocd-values.yaml"),
            "--wait",
            "--timeout",
            "10m",
        ],
        environment=environment,
    )
    for manifest in ("project.yaml", "app-of-apps.yaml"):
        run(
            [
                "kubectl",
                "apply",
                "--filename",
                str(ROOT / "argocd" / "bootstrap" / manifest),
            ],
            environment=environment,
        )


def configure_secrets(environment: dict[str, str]) -> None:
    ensure_namespace("observability", environment)
    create_secret(
        "grafana-admin",
        "observability",
        {
            "admin-user": "admin",
            "admin-password": require_environment("GRAFANA_ADMIN_PASSWORD"),
        },
        environment,
    )
    ensure_namespace("cert-manager", environment)
    create_secret(
        "cloudflare-api-token",
        "cert-manager",
        {"api-token": require_environment("CLOUDFLARE_ACCESS_TOKEN")},
        environment,
    )


def wait_for_argocd_application(
    name: str,
    environment: dict[str, str],
    *,
    timeout_seconds: int = 300,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while True:
        result = subprocess.run(
            [
                "kubectl",
                "get",
                "application",
                name,
                "--namespace",
                "argocd",
                "--output",
                "json",
            ],
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            application = json.loads(result.stdout)
            conditions = application.get("status", {}).get("conditions", [])
            comparison_errors = [
                condition.get("message", "")
                for condition in conditions
                if condition.get("type") == "ComparisonError"
            ]
            if comparison_errors:
                raise RuntimeError(
                    f"Argo CD application {name} cannot load its manifests: "
                    f"{'; '.join(comparison_errors)}"
                )
            status = application.get("status", {})
            sync_status = status.get("sync", {}).get("status", "")
            health_status = status.get("health", {}).get("status", "")
            if sync_status == "Synced" and health_status == "Healthy":
                return
        if time.monotonic() >= deadline:
            detail = result.stderr.strip() if result.returncode else (
                f"sync={sync_status}, health={health_status}"
            )
            raise RuntimeError(
                f"Timed out waiting for Argo CD application {name}: {detail}"
            )
        time.sleep(3)


def render_issuer(environment: dict[str, str]) -> Path:
    stage = os.environ.get("STAGE", "staging")
    template_environment = Environment(
        loader=FileSystemLoader(ROOT / "k8s" / "templates"),
        undefined=StrictUndefined,
        autoescape=False,
    )
    document = template_environment.get_template("cluster-issuer.yaml.j2").render(
        stage=stage,
        step_ca_url=require_environment("STEP_CA_URL"),
        acme_email=os.environ.get("ACME_EMAIL", "admin@chip-in.net"),
    )
    RENDERED_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    output = RENDERED_DIR / "cluster-issuer.yaml"
    output.write_text(document, encoding="utf-8")
    output.chmod(0o600)
    apply_yaml(document, environment)
    return output


def main() -> None:
    configure_logging()
    require_command("kubectl")
    require_command("helm")
    aws_environment = assume_role_environment()
    run(
        ["python3", str(ROOT / "scripts" / "connect-ports.py")],
        environment=aws_environment,
    )
    fetch_kubeconfig(aws_environment)
    environment = kubectl_environment()
    install_cilium(environment)
    install_argocd(environment)
    configure_secrets(environment)
    wait_for_argocd_application("ztnaas-infra", environment)
    wait_for_argocd_application("cert-manager", environment)
    run(
        ["kubectl", "wait", "--for=condition=Established", "crd/clusterissuers.cert-manager.io", "--timeout=5m"],
        environment=environment,
    )
    render_issuer(environment)
    logging.info("Argo CD bootstrap completed")
    logging.info("Run kubectl get applications -n argocd to monitor synchronization")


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
