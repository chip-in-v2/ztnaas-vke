import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import yaml


SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "install-infra-apps.py"
SPEC = importlib.util.spec_from_file_location(
    "scripts.install_infra_apps",
    SCRIPT_PATH,
)
assert SPEC is not None and SPEC.loader is not None
INSTALL_INFRA_APPS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(INSTALL_INFRA_APPS)


class BootstrapAuthenticationTests(unittest.TestCase):
    @patch.object(INSTALL_INFRA_APPS, "configure_logging")
    @patch.object(INSTALL_INFRA_APPS, "require_command")
    @patch.object(
        INSTALL_INFRA_APPS,
        "assume_role_environment",
        return_value={"AWS_SESSION_TOKEN": "session-token"},
    )
    @patch.object(INSTALL_INFRA_APPS, "run")
    @patch.object(INSTALL_INFRA_APPS, "fetch_kubeconfig")
    @patch.object(INSTALL_INFRA_APPS, "kubectl_environment", return_value={})
    @patch.object(INSTALL_INFRA_APPS, "install_cilium")
    @patch.object(INSTALL_INFRA_APPS, "install_argocd")
    @patch.object(INSTALL_INFRA_APPS, "configure_secrets")
    @patch.object(INSTALL_INFRA_APPS, "configure_manager_secrets")
    @patch.object(INSTALL_INFRA_APPS, "wait_for_argocd_application")
    @patch.object(INSTALL_INFRA_APPS, "render_issuer")
    @patch.object(INSTALL_INFRA_APPS, "configure_step_issuer")
    @patch.object(INSTALL_INFRA_APPS, "configure_server_certificate")
    @patch.object(INSTALL_INFRA_APPS, "configure_hub_certificate")
    @patch.object(INSTALL_INFRA_APPS, "configure_spn_inventory")
    def test_reuses_one_assumed_role_for_tunnel_and_ssm(
        self,
        _configure_spn_inventory,
        _configure_hub_certificate,
        _configure_server_certificate,
        _configure_step_issuer,
        _render_issuer,
        _wait_for_application,
        _configure_manager_secrets,
        _configure_secrets,
        _install_argocd,
        _install_cilium,
        _kubectl_environment,
        fetch_kubeconfig,
        command_run,
        assume_role_environment,
        _require_command,
        _configure_logging,
    ) -> None:
        INSTALL_INFRA_APPS.main()

        assume_role_environment.assert_called_once_with()
        connect_call = command_run.call_args_list[0]
        self.assertEqual(
            connect_call.args[0][1],
            str(Path(INSTALL_INFRA_APPS.__file__).parent / "connect-ports.py"),
        )
        self.assertEqual(
            connect_call.kwargs["environment"],
            {"AWS_SESSION_TOKEN": "session-token"},
        )
        fetch_kubeconfig.assert_called_once_with(
            {"AWS_SESSION_TOKEN": "session-token"}
        )


class CiliumInstallTests(unittest.TestCase):
    @patch.object(INSTALL_INFRA_APPS.subprocess, "run")
    @patch.object(INSTALL_INFRA_APPS, "run")
    def test_gateway_api_apply_forces_existing_field_ownership(
        self,
        command_run,
        subprocess_run,
    ) -> None:
        subprocess_run.return_value = Mock(returncode=1)

        INSTALL_INFRA_APPS.install_cilium({"KUBECONFIG": "/tmp/config"})

        gateway_api_command = command_run.call_args_list[0].args[0]
        self.assertIn("--server-side", gateway_api_command)
        self.assertIn("--force-conflicts", gateway_api_command)
        self.assertEqual(
            gateway_api_command[-1],
            "https://github.com/kubernetes-sigs/gateway-api/releases/"
            "download/v1.7.1/standard-install.yaml",
        )

    @patch.object(INSTALL_INFRA_APPS.subprocess, "run")
    @patch.object(INSTALL_INFRA_APPS, "run")
    def test_existing_release_is_managed_by_argocd(
        self,
        command_run,
        subprocess_run,
    ) -> None:
        subprocess_run.return_value = Mock(returncode=0)

        INSTALL_INFRA_APPS.install_cilium({"KUBECONFIG": "/tmp/config"})

        command_run.assert_not_called()


class ArgoCdApplicationTests(unittest.TestCase):
    @patch.object(INSTALL_INFRA_APPS.subprocess, "run")
    def test_wait_for_application_accepts_synced_healthy_status(
        self,
        subprocess_run,
    ) -> None:
        subprocess_run.return_value = Mock(
            returncode=0,
            stdout=json.dumps(
                {
                    "status": {
                        "sync": {"status": "Synced"},
                        "health": {"status": "Healthy"},
                    }
                }
            ),
            stderr="",
        )

        INSTALL_INFRA_APPS.wait_for_argocd_application("cert-manager", {})

    @patch.object(INSTALL_INFRA_APPS.subprocess, "run")
    def test_wait_for_application_reports_comparison_error(
        self,
        subprocess_run,
    ) -> None:
        subprocess_run.return_value = Mock(
            returncode=0,
            stdout=json.dumps(
                {
                    "status": {
                        "conditions": [
                            {
                                "type": "ComparisonError",
                                "message": "argocd/apps: app path does not exist",
                            }
                        ]
                    }
                }
            ),
            stderr="",
        )

        with self.assertRaisesRegex(RuntimeError, "app path does not exist"):
            INSTALL_INFRA_APPS.wait_for_argocd_application("ztnaas-infra", {})


class SpnBootstrapTests(unittest.TestCase):
    @patch.object(INSTALL_INFRA_APPS, "run")
    @patch.object(INSTALL_INFRA_APPS, "apply_yaml")
    def test_hub_certificate_uses_step_issuer(self, apply_yaml, command_run) -> None:
        with patch.dict(
            INSTALL_INFRA_APPS.os.environ,
            {"ZONE": "example.com"},
            clear=True,
        ):
            INSTALL_INFRA_APPS.configure_hub_certificate({})

        certificate = yaml.safe_load(apply_yaml.call_args.args[0])
        self.assertEqual(
            certificate["spec"]["issuerRef"],
            {
                "group": "certmanager.step.sm",
                "kind": "StepIssuer",
                "name": "step-issuer",
            },
        )
        self.assertEqual(certificate["spec"]["dnsNames"], ["spn-hub.example.com"])
        command_run.assert_called_once()

    def test_master_realm_has_gateway_and_hub_bootstrap_resources(self) -> None:
        realm = INSTALL_INFRA_APPS.new_master_realm("example.com")

        self.assertEqual(realm["name"], "master")
        self.assertEqual(realm["virtualHosts"][0]["name"], "spn-manager")
        self.assertEqual(realm["hubs"][0]["fqdn"], "spn-hub.example.com")
        self.assertEqual(realm["hubs"][0]["serverPort"], 4433)
        self.assertIn("BEGIN PRIVATE KEY", realm["deviceIdSigningKey"])
        self.assertIn("BEGIN PUBLIC KEY", realm["deviceIdVerificationKey"])


class CertificateIssuerTests(unittest.TestCase):
    @patch.object(INSTALL_INFRA_APPS, "run")
    @patch.object(INSTALL_INFRA_APPS, "apply_yaml")
    @patch.object(INSTALL_INFRA_APPS, "create_secret")
    @patch.object(INSTALL_INFRA_APPS, "ensure_namespace")
    @patch.object(INSTALL_INFRA_APPS.Path, "read_bytes", return_value=b"ca-bundle")
    @patch.object(INSTALL_INFRA_APPS.Path, "is_file", return_value=True)
    def test_step_issuer_is_configured_for_every_stage(
        self,
        _is_file,
        _read_bytes,
        _ensure_namespace,
        create_secret,
        apply_yaml,
        _command_run,
    ) -> None:
        environment = {
            "JWK_PROVISIONER_PASSWORD": "password",
            "JWK_KID": "kid",
            "STEP_CA_URL": "https://ca.example.com",
        }

        with patch.dict(INSTALL_INFRA_APPS.os.environ, environment, clear=True):
            INSTALL_INFRA_APPS.configure_step_issuer({})

        create_secret.assert_called_once_with(
            "step-issuer-provisioner-password",
            "spn",
            {"password": "password"},
            {},
        )
        issuer = yaml.safe_load(apply_yaml.call_args.args[0])
        self.assertEqual(issuer["apiVersion"], "certmanager.step.sm/v1beta1")
        self.assertEqual(issuer["metadata"]["namespace"], "spn")
        self.assertEqual(issuer["spec"]["provisioner"]["kid"], "kid")

    @patch.object(INSTALL_INFRA_APPS, "run")
    @patch.object(INSTALL_INFRA_APPS, "apply_yaml")
    def test_staging_server_certificate_uses_step_issuer(
        self, apply_yaml, _command_run
    ) -> None:
        with patch.dict(
            INSTALL_INFRA_APPS.os.environ,
            {"STAGE": "staging", "ZONE": "example.com"},
            clear=True,
        ):
            INSTALL_INFRA_APPS.configure_server_certificate({})

        certificate = yaml.safe_load(apply_yaml.call_args.args[0])
        self.assertEqual(
            certificate["spec"]["issuerRef"],
            {
                "group": "certmanager.step.sm",
                "kind": "StepIssuer",
                "name": "step-issuer",
            },
        )

    @patch.object(INSTALL_INFRA_APPS, "run")
    @patch.object(INSTALL_INFRA_APPS, "apply_yaml")
    def test_production_server_certificate_uses_letsencrypt_cluster_issuer(
        self, apply_yaml, _command_run
    ) -> None:
        with patch.dict(
            INSTALL_INFRA_APPS.os.environ,
            {"STAGE": "production", "ZONE": "example.com"},
            clear=True,
        ):
            INSTALL_INFRA_APPS.configure_server_certificate({})

        certificate = yaml.safe_load(apply_yaml.call_args.args[0])
        self.assertEqual(
            certificate["spec"]["issuerRef"],
            {
                "group": "cert-manager.io",
                "kind": "ClusterIssuer",
                "name": "ztnaas-issuer",
            },
        )


class FetchKubeconfigTests(unittest.TestCase):
    @patch.object(INSTALL_INFRA_APPS, "require_command")
    @patch.object(
        INSTALL_INFRA_APPS,
        "resolve_ssm_instance_id",
        return_value="mi-test",
    )
    @patch.object(INSTALL_INFRA_APPS, "run")
    @patch.object(INSTALL_INFRA_APPS.subprocess, "run")
    def test_reads_kubeconfig_directly_from_host(
        self,
        invocation_run,
        command_run,
        _resolve_ssm_instance_id,
        _require_command,
    ) -> None:
        command_run.return_value = Mock(
            stdout=json.dumps({"Command": {"CommandId": "command-id"}})
        )
        invocation_run.return_value = Mock(
            stdout=json.dumps(
                {
                    "Status": "Success",
                    "StandardOutputContent": "apiVersion: v1\n",
                }
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(
                INSTALL_INFRA_APPS,
                "KUBECONFIG",
                Path(directory) / "config",
            ):
                INSTALL_INFRA_APPS.fetch_kubeconfig({"AWS_REGION": "test-region"})

        command = command_run.call_args.args[0]
        parameters = json.loads(command[command.index("--parameters") + 1])
        self.assertEqual(
            parameters["commands"],
            ["cat /etc/rancher/k3s/k3s.yaml"],
        )


if __name__ == "__main__":
    unittest.main()
