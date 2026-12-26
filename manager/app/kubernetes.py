from __future__ import annotations

import base64
import time
from typing import Any

from kubernetes import client, config
from kubernetes.client.rest import ApiException

from .config import Settings


class KubernetesClient:
    def __init__(self, settings: Settings) -> None:
        try:
            config.load_incluster_config()
        except config.ConfigException:
            config.load_kube_config()
        self.settings = settings
        self.apps = client.AppsV1Api()
        self.core = client.CoreV1Api()
        self.custom = client.CustomObjectsApi()

    def create_bff_consumer(
        self, bff_name: str, common_name: str, hostname: str
    ) -> tuple[str, str, str]:
        resource_name = f"spn-bff-{bff_name}"
        if self.settings.stage == "staging":
            server_issuer = {
                "group": "certmanager.step.sm",
                "kind": "StepIssuer",
                "name": "step-issuer",
            }
        else:
            server_issuer = {
                "group": "cert-manager.io",
                "kind": "ClusterIssuer",
                "name": "ztnaas-issuer",
            }
        server_certificate = {
            "apiVersion": "cert-manager.io/v1",
            "kind": "Certificate",
            "metadata": {"name": f"{resource_name}-server", "namespace": "spn"},
            "spec": {
                "secretName": f"{resource_name}-server-tls",
                "commonName": hostname,
                "dnsNames": [hostname],
                "usages": ["server auth"],
                "issuerRef": server_issuer,
            },
        }
        self._apply_custom(
            "cert-manager.io",
            "v1",
            "spn",
            "certificates",
            server_certificate["metadata"]["name"],
            server_certificate,
        )
        certificate = {
            "apiVersion": "cert-manager.io/v1",
            "kind": "Certificate",
            "metadata": {"name": f"{resource_name}-client", "namespace": "spn"},
            "spec": {
                "secretName": f"{resource_name}-tls",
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
        self._apply_custom(
            "cert-manager.io",
            "v1",
            "spn",
            "certificates",
            certificate["metadata"]["name"],
            certificate,
        )
        labels = {"app.kubernetes.io/name": resource_name, "app.kubernetes.io/part-of": "ztnaas"}
        deployment = client.V1Deployment(
            metadata=client.V1ObjectMeta(name=resource_name, namespace="spn", labels=labels),
            spec=client.V1DeploymentSpec(
                replicas=1,
                selector=client.V1LabelSelector(match_labels=labels),
                template=client.V1PodTemplateSpec(
                    metadata=client.V1ObjectMeta(labels=labels),
                    spec=client.V1PodSpec(
                        security_context=client.V1PodSecurityContext(
                            seccomp_profile=client.V1SeccompProfile(type="RuntimeDefault")
                        ),
                        containers=[
                            client.V1Container(
                                name="consumer",
                                image="ghcr.io/chip-in-v2/spnagent/consumer:latest",
                                env=[
                                    client.V1EnvVar(name="SPN_HUB_HOSTNAME", value=f"spn-hub.{self.settings.zone}"),
                                    client.V1EnvVar(name="SPN_HUB_PORT", value="4433"),
                                    client.V1EnvVar(name="SPN_AGENT_TRUST_CERTIFICATE_ROOT", value="/certs/ca.crt"),
                                    client.V1EnvVar(name="SPN_AGENT_CLIENT_CERTIFICATE", value="/certs/tls.crt"),
                                    client.V1EnvVar(name="SPN_AGENT_CLIENT_CERTIFICATE_KEY", value="/certs/tls.key"),
                                    client.V1EnvVar(name="BIND_ADDRESS", value="0.0.0.0:9090"),
                                    client.V1EnvVar(name="RUST_LOG", value="info"),
                                ],
                                ports=[client.V1ContainerPort(name="proxy", container_port=9090)],
                                security_context=client.V1SecurityContext(allow_privilege_escalation=False),
                                volume_mounts=[client.V1VolumeMount(name="client-certificate", mount_path="/certs", read_only=True)],
                            )
                        ],
                        volumes=[
                            client.V1Volume(
                                name="client-certificate",
                                secret=client.V1SecretVolumeSource(secret_name=f"{resource_name}-tls"),
                            )
                        ],
                    ),
                ),
            ),
        )
        try:
            self.apps.read_namespaced_deployment(resource_name, "spn")
            self.apps.replace_namespaced_deployment(resource_name, "spn", deployment)
        except ApiException as error:
            if error.status != 404:
                raise
            self.apps.create_namespaced_deployment("spn", deployment)

        service = client.V1Service(
            metadata=client.V1ObjectMeta(name=resource_name, namespace="spn"),
            spec=client.V1ServiceSpec(
                selector=labels,
                ports=[client.V1ServicePort(name="proxy", port=9090, target_port="proxy")],
            ),
        )
        try:
            existing = self.core.read_namespaced_service(resource_name, "spn")
            service.metadata.resource_version = existing.metadata.resource_version
            self.core.replace_namespaced_service(resource_name, "spn", service)
        except ApiException as error:
            if error.status != 404:
                raise
            self.core.create_namespaced_service("spn", service)
        tls_secret = self.wait_for_secret(f"{resource_name}-server-tls")
        return (
            f"http://{resource_name}.spn.svc.cluster.local:9090",
            tls_secret["tls.crt"],
            tls_secret["tls.key"],
        )

    def wait_for_secret(self, name: str) -> dict[str, str]:
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            try:
                secret = self.core.read_namespaced_secret(name, "spn")
                data = secret.data or {}
                if "tls.crt" in data and "tls.key" in data:
                    return {
                        key: base64.b64decode(value).decode("ascii")
                        for key, value in data.items()
                        if key in {"tls.crt", "tls.key", "ca.crt"}
                    }
            except ApiException as error:
                if error.status != 404:
                    raise
            time.sleep(3)
        raise TimeoutError(f"TLS Secret {name} was not ready")

    def delete_bff_consumer(self, bff_name: str) -> None:
        resource_name = f"spn-bff-{bff_name}"
        for operation in (
            lambda: self.apps.delete_namespaced_deployment(resource_name, "spn"),
            lambda: self.core.delete_namespaced_service(resource_name, "spn"),
            lambda: self.custom.delete_namespaced_custom_object(
                "cert-manager.io", "v1", "spn", "certificates", f"{resource_name}-client"
            ),
            lambda: self.custom.delete_namespaced_custom_object(
                "cert-manager.io", "v1", "spn", "certificates", f"{resource_name}-server"
            ),
        ):
            try:
                operation()
            except ApiException as error:
                if error.status != 404:
                    raise

    def _apply_custom(
        self,
        group: str,
        version: str,
        namespace: str,
        plural: str,
        name: str,
        body: dict[str, Any],
    ) -> None:
        try:
            current = self.custom.get_namespaced_custom_object(
                group, version, namespace, plural, name
            )
            body["metadata"]["resourceVersion"] = current["metadata"]["resourceVersion"]
            self.custom.replace_namespaced_custom_object(
                group, version, namespace, plural, name, body
            )
        except ApiException as error:
            if error.status != 404:
                raise
            self.custom.create_namespaced_custom_object(
                group, version, namespace, plural, body
            )
