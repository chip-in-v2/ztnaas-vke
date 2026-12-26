#!/usr/bin/env python3
from __future__ import annotations

import base64
import json
import logging
import os
import secrets
import subprocess
import time
import urllib.request
from pathlib import Path

import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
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
        resolve_cloudflare_zone_id,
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
        resolve_cloudflare_zone_id,
        resolve_ssm_instance_id,
        run,
    )


KUBECONFIG = Path.home() / ".kube" / "config"
ARGOCD_CHART_VERSION = "10.20.12"
CILIUM_CHART_VERSION = "1.20.6"
GATEWAY_API_VERSION = "v1.7.1"
INITIAL_ADMIN_SECRET = "initial-admin-secret"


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


def apply_yaml(
    document: str,
    environment: dict[str, str],
    *,
    attempts: int = 5,
) -> None:
    result: subprocess.CompletedProcess[str] | None = None
    for attempt in range(1, attempts + 1):
        result = subprocess.run(
            ["kubectl", "apply", "-f", "-"],
            input=document,
            text=True,
            env=environment,
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            break
        error = result.stderr.strip()
        transient = any(
            marker in error
            for marker in (
                "context deadline exceeded",
                "Client.Timeout",
                "TLS handshake timeout",
                "Unable to connect to the server",
                "websocket: close sent",
            )
        )
        if not transient or attempt == attempts:
            raise RuntimeError(f"kubectl apply failed: {error}")
        logging.warning(
            "Kubernetes API request timed out; retrying apply (%d/%d)",
            attempt + 1,
            attempts,
        )
        time.sleep(min(2 ** (attempt - 1), 8))
    assert result is not None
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


def read_secret_value(
    name: str,
    namespace: str,
    key: str,
    environment: dict[str, str],
) -> str | None:
    result = subprocess.run(
        [
            "kubectl",
            "get",
            "secret",
            name,
            f"--namespace={namespace}",
            "--output",
            "json",
        ],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        return None
    data = json.loads(result.stdout).get("data", {})
    encoded = data.get(key)
    if not encoded:
        return None
    return base64.b64decode(encoded).decode("utf-8")


def ensure_random_password(
    namespace: str,
    environment: dict[str, str],
    *,
    username: str = "admin",
    extra: dict[str, str] | None = None,
    fallback: tuple[str, str] | None = None,
) -> str:
    password = read_secret_value(
        INITIAL_ADMIN_SECRET,
        namespace,
        "password",
        environment,
    )
    if password is None and fallback is not None:
        password = read_secret_value(
            fallback[0],
            namespace,
            fallback[1],
            environment,
        )
    password = password or secrets.token_urlsafe(32)
    values = {"username": username, "password": password}
    values.update(extra or {})
    create_secret(INITIAL_ADMIN_SECRET, namespace, values, environment)
    return password


def ensure_secret_password(
    name: str,
    namespace: str,
    key: str,
    environment: dict[str, str],
    *,
    disallowed: set[str] | None = None,
    fallback: tuple[str, str] | None = None,
) -> str:
    password = read_secret_value(name, namespace, key, environment)
    if password is None and fallback is not None:
        password = read_secret_value(
            fallback[0],
            namespace,
            fallback[1],
            environment,
        )
        if password is not None:
            create_secret(name, namespace, {key: password}, environment)
    if password is None or (disallowed and password in disallowed):
        password = secrets.token_urlsafe(32)
        while disallowed and password in disallowed:
            password = secrets.token_urlsafe(32)
        create_secret(name, namespace, {key: password}, environment)
    return password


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
        path = ROOT / "argocd" / "bootstrap" / manifest
        if manifest == "app-of-apps.yaml":
            application = yaml.safe_load(path.read_text(encoding="utf-8"))
            stage = os.environ.get("STAGE", "staging")
            if stage not in {"staging", "production"}:
                raise RuntimeError("STAGE must be either staging or production")
            application["spec"]["source"]["targetRevision"] = (
                "main" if stage == "production" else "develop"
            )
            application["spec"]["syncPolicy"]["automated"]["selfHeal"] = (
                stage == "production"
            )
            apply_yaml(
                yaml.safe_dump(application, sort_keys=False),
                environment,
            )
        else:
            run(
                [
                    "kubectl",
                    "apply",
                    "--filename",
                    str(path),
                ],
                environment=environment,
            )


def repository_application_names() -> list[str]:
    names = []
    for path in sorted((ROOT / "argocd" / "apps").glob("*.yaml")):
        application = yaml.safe_load(path.read_text(encoding="utf-8"))
        if (
            application.get("kind") == "Application"
            and application.get("spec", {}).get("source", {}).get("repoURL")
            == "https://github.com/chip-in-v2/ztnaas-vke.git"
        ):
            names.append(str(application["metadata"]["name"]))
    return names


def set_repository_application_revisions(
    environment: dict[str, str],
) -> None:
    stage = os.environ.get("STAGE", "staging")
    if stage not in {"staging", "production"}:
        raise RuntimeError("STAGE must be either staging or production")
    revision = "main" if stage == "production" else "develop"
    for name in repository_application_names():
        run(
            [
                "kubectl",
                "patch",
                "application",
                name,
                "--namespace",
                "argocd",
                "--type",
                "merge",
                "--patch",
                json.dumps({"spec": {"source": {"targetRevision": revision}}}),
            ],
            environment=environment,
        )


def configure_manager_secrets(environment: dict[str, str]) -> None:
    ensure_namespace("identity", environment)
    keycloak_password = ensure_random_password(
        "identity",
        environment,
        fallback=("keycloak-admin", "admin-password"),
    )
    keycloak_db_password = ensure_secret_password(
        "keycloak-db",
        "identity",
        "password",
        environment,
        disallowed={keycloak_password},
        fallback=("keycloak-admin", "password"),
    )

    ensure_namespace("manager", environment)
    manager_db_password = ensure_secret_password(
        "manager-db",
        "manager",
        "password",
        environment,
    )
    manager_db_postgres_password = ensure_secret_password(
        "manager-db",
        "manager",
        "postgres-password",
        environment,
        disallowed={manager_db_password},
    )
    create_secret(
        "manager-db",
        "manager",
        {
            "postgres-password": manager_db_postgres_password,
            "password": manager_db_password,
        },
        environment,
    )

    ensure_namespace("spn", environment)
    create_secret(
        "step-issuer-provisioner-password",
        "spn",
        {"password": require_environment("JWK_PROVISIONER_PASSWORD")},
        environment,
    )
    create_secret(
        "manager-api",
        "spn",
        {
            "database-url": (
                "postgresql+psycopg://ztnaas:"
                f"{manager_db_password}@manager-db-postgresql.manager.svc.cluster.local:5432/ztnaas"
            ),
            "oidc-issuer": (
                "https://spn-manager.master-on."
                f"{require_environment('ZONE')}/auth/realms/master"
            ),
            "oidc-jwks-url": (
                "http://keycloak.identity.svc.cluster.local/auth/realms/master/"
                "protocol/openid-connect/certs"
            ),
            "zone": require_environment("ZONE"),
            "cloudflare-api-token": require_environment("CLOUDFLARE_ACCESS_TOKEN"),
            "cloudflare-zone-id": resolve_cloudflare_zone_id(),
            "stage": os.environ.get("STAGE", "staging"),
            "step-ca-url": require_environment("STEP_CA_URL"),
            "step-ca-fingerprint": require_environment("STEP_CA_FINGERPRINT"),
            "jwk-kid": require_environment("JWK_KID"),
        },
        environment,
    )
    create_secret(
        INITIAL_ADMIN_SECRET,
        "spn",
        {"username": "admin", "password": keycloak_password},
        environment,
    )


def configure_secrets(environment: dict[str, str]) -> None:
    ensure_namespace("observability", environment)
    ensure_random_password(
        "observability",
        environment,
        fallback=("grafana-admin", "admin-password"),
    )

    ensure_namespace("argocd", environment)
    if (
        read_secret_value(
            INITIAL_ADMIN_SECRET,
            "argocd",
            "password",
            environment,
        )
        is None
    ):
        argocd_password = read_secret_value(
            "argocd-initial-admin-secret",
            "argocd",
            "password",
            environment,
        )
        if argocd_password is None:
            raise RuntimeError(
                "Argo CD initial admin password Secret is not available "
                "after installation"
            )
        create_secret(
            INITIAL_ADMIN_SECRET,
            "argocd",
            {"username": "admin", "password": argocd_password},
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
        elif (
            "applications.argoproj.io" in result.stderr
            and "not found" in result.stderr.casefold()
            and name != "ztnaas-infra"
        ):
            parent = subprocess.run(
                [
                    "kubectl",
                    "get",
                    "application",
                    "ztnaas-infra",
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
            if parent.returncode == 0:
                parent_revision = (
                    json.loads(parent.stdout)
                    .get("status", {})
                    .get("sync", {})
                    .get("revision", "")
                )
                raise RuntimeError(
                    f"Argo CD application {name} is not present in "
                    f"revision {parent_revision or '<unknown>'}; merge and push "
                    f"the required argocd/apps/{name}.yaml manifest to the "
                    "ztnaas-infra target branch"
                )
        if time.monotonic() >= deadline:
            detail = result.stderr.strip() if result.returncode else (
                f"sync={sync_status}, health={health_status}"
            )
            raise RuntimeError(
                f"Timed out waiting for Argo CD application {name}: {detail}"
            )
        time.sleep(3)


def configure_step_issuer(environment: dict[str, str]) -> None:
    ensure_namespace("spn", environment)
    create_secret(
        "step-issuer-provisioner-password",
        "spn",
        {"password": require_environment("JWK_PROVISIONER_PASSWORD")},
        environment,
    )
    ca_bundle_path = Path("/etc/ssl/certs/ca-certificates.crt")
    if not ca_bundle_path.is_file():
        raise RuntimeError(f"CA bundle does not exist at {ca_bundle_path}")
    document = {
        "apiVersion": "certmanager.step.sm/v1beta1",
        "kind": "StepIssuer",
        "metadata": {"name": "step-issuer", "namespace": "spn"},
        "spec": {
            "url": require_environment("STEP_CA_URL"),
            "caBundle": base64.b64encode(
                ca_bundle_path.read_bytes()
            ).decode("ascii"),
            "provisioner": {
                "name": "cert-manager",
                "kid": require_environment("JWK_KID"),
                "passwordRef": {
                    "name": "step-issuer-provisioner-password",
                    "key": "password",
                },
            },
        },
    }
    apply_yaml(yaml.safe_dump(document, sort_keys=False), environment)


def read_secret_text(name: str, key: str, environment: dict[str, str]) -> str:
    result = run(
        [
            "kubectl",
            "get",
            "secret",
            name,
            "--namespace=spn",
            "--output",
            "json",
        ],
        environment=environment,
        capture_output=True,
    )
    data = json.loads(result.stdout).get("data", {})
    if key not in data:
        raise RuntimeError(f"Secret {name} does not contain {key}")
    return base64.b64decode(data[key]).decode("ascii")


def new_master_realm(zone: str) -> dict:
    manager_zone = f"master-on.{zone}"
    device_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    signing_key = device_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    verification_key = device_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return {
        "name": "master",
        "title": "ZTNaaS master realm",
        "description": "Master realm for ZTNaaS infrastructure management.",
        "deviceIdSigningKey": signing_key,
        "deviceIdVerificationKey": verification_key,
        "sessionTimeout": 2592000,
        "administrators": [],
        "expiredAt": "not-implemented",
        "disabled": False,
        "zones": [
            {
                "name": manager_zone,
                "title": manager_zone,
                "description": "ZTNaaS management zone.",
                "subdomains": [
                    {"name": "spn-manager", "title": "SPN Manager"}
                ],
            }
        ],
        "virtualHosts": [
            {
                "name": "spn-manager",
                "title": "SPN Manager",
                "subdomain": (
                    f"urn:chip-in:subdomain:master:{manager_zone}:spn-manager"
                ),
                "disabled": False,
            }
        ],
        "routingChains": [
            {
                "name": "default",
                "title": "Default SPN Manager route",
                "rules": [
                    {
                        "match": (
                            f"hostname.equals('spn-manager.{manager_zone}') and "
                            "request.path.starts_with('/auth')"
                        ),
                        "action": {
                            "type": "proxy",
                            "upstream": "http://keycloak.identity.svc.cluster.local",
                        },
                    },
                    {
                        "match": f"hostname.equals('spn-manager.{manager_zone}')",
                        "action": {
                            "type": "proxy",
                            "upstream": "http://spn-manager.spn.svc.cluster.local",
                        },
                    }
                ],
            }
        ],
        "hubs": [
            {
                "name": "hub1",
                "title": "ZTNaaS Hub",
                "fqdn": f"spn-hub.{zone}",
                "serverAddress": "0.0.0.0",
                "serverPort": 4433,
                "attributes": {},
                "services": [],
            }
        ],
    }


def configure_spn_inventory(environment: dict[str, str]) -> None:
    zone = require_environment("ZONE")
    existing = subprocess.run(
        [
            "kubectl",
            "get",
            "secret",
            "spn-inventory-config",
            "--namespace=spn",
            "--output=jsonpath={.data.config\\.yaml}",
        ],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    if existing.returncode == 0 and existing.stdout.strip():
        config = yaml.safe_load(
            base64.b64decode(existing.stdout.strip()).decode("utf-8")
        )
        realm = config["realms"][0]
    else:
        realm = new_master_realm(zone)
        config = {"realms": [realm]}

    with urllib.request.urlopen(
        f"{require_environment('STEP_CA_URL').rstrip('/')}/roots.pem",
        timeout=30,
    ) as response:
        realm["cacert"] = response.read().decode("ascii")
    realm["virtualHosts"][0]["certificate"] = read_secret_text(
        "spn-manager-tls", "tls.crt", environment
    )
    realm["virtualHosts"][0]["key"] = read_secret_text(
        "spn-manager-tls", "tls.key", environment
    )
    realm["hubs"][0]["serverCert"] = read_secret_text(
        "spn-hub-tls", "tls.crt", environment
    )
    realm["hubs"][0]["serverCertKey"] = read_secret_text(
        "spn-hub-tls", "tls.key", environment
    )
    create_secret(
        "spn-inventory-config",
        "spn",
        {"config.yaml": yaml.safe_dump(config, sort_keys=False)},
        environment,
    )


def configure_hub_certificate(environment: dict[str, str]) -> None:
    zone = require_environment("ZONE")
    hub_fqdn = f"spn-hub.{zone}"
    certificate = {
        "apiVersion": "cert-manager.io/v1",
        "kind": "Certificate",
        "metadata": {"name": "spn-hub", "namespace": "spn"},
        "spec": {
            "secretName": "spn-hub-tls",
            "commonName": hub_fqdn,
            "dnsNames": [hub_fqdn],
            "usages": ["server auth"],
            "issuerRef": {
                "group": "certmanager.step.sm",
                "kind": "StepIssuer",
                "name": "step-issuer",
            },
        },
    }
    apply_yaml(yaml.safe_dump(certificate, sort_keys=False), environment)
    run(
        [
            "kubectl",
            "wait",
            "--for=condition=Ready",
            "certificate/spn-hub",
            "--namespace=spn",
            "--timeout=10m",
        ],
        environment=environment,
    )


def configure_server_certificate(environment: dict[str, str]) -> None:
    stage = os.environ.get("STAGE", "staging")
    if stage not in {"staging", "production"}:
        raise RuntimeError("STAGE must be either staging or production")
    zone = require_environment("ZONE")
    certificate_fqdn = f"spn-manager.master-on.{zone}"
    if stage == "staging":
        issuer_reference = {
            "group": "certmanager.step.sm",
            "kind": "StepIssuer",
            "name": "step-issuer",
        }
    else:
        issuer_reference = {
            "group": "cert-manager.io",
            "kind": "ClusterIssuer",
            "name": "ztnaas-issuer",
        }
    certificate = {
        "apiVersion": "cert-manager.io/v1",
        "kind": "Certificate",
        "metadata": {"name": "spn-manager", "namespace": "spn"},
        "spec": {
            "secretName": "spn-manager-tls",
            "commonName": certificate_fqdn,
            "dnsNames": [certificate_fqdn],
            "usages": ["server auth"],
            "issuerRef": issuer_reference,
        },
    }
    apply_yaml(yaml.safe_dump(certificate, sort_keys=False), environment)
    run(
        [
            "kubectl",
            "wait",
            "--for=condition=Ready",
            "certificate/spn-manager",
            "--namespace=spn",
            "--timeout=10m",
        ],
        environment=environment,
    )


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
    configure_manager_secrets(environment)
    wait_for_argocd_application("ztnaas-infra", environment)
    set_repository_application_revisions(environment)
    wait_for_argocd_application("cert-manager", environment)
    run(
        ["kubectl", "wait", "--for=condition=Established", "crd/clusterissuers.cert-manager.io", "--timeout=5m"],
        environment=environment,
    )
    render_issuer(environment)
    wait_for_argocd_application("step-issuer", environment)
    run(
        [
            "kubectl",
            "wait",
            "--for=condition=Established",
            "crd/stepissuers.certmanager.step.sm",
            "--timeout=5m",
        ],
        environment=environment,
    )
    configure_step_issuer(environment)
    configure_server_certificate(environment)
    configure_hub_certificate(environment)
    configure_spn_inventory(environment)
    run(
        [
            "kubectl",
            "rollout",
            "restart",
            "statefulset/spn-inventory",
            "--namespace=spn",
        ],
        environment=environment,
    )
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
