import base64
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


class ArgoCdBootstrapTests(unittest.TestCase):
    @patch.object(INSTALL_INFRA_APPS, "run")
    @patch.object(INSTALL_INFRA_APPS, "apply_yaml")
    def test_staging_app_of_apps_tracks_develop(
        self,
        apply_yaml,
        _command_run,
    ) -> None:
        with patch.dict(INSTALL_INFRA_APPS.os.environ, {"STAGE": "staging"}, clear=True):
            INSTALL_INFRA_APPS.install_argocd({})

        application = yaml.safe_load(apply_yaml.call_args.args[0])
        self.assertEqual(
            application["spec"]["source"]["targetRevision"],
            "develop",
        )

    @patch.object(INSTALL_INFRA_APPS, "run")
    @patch.object(INSTALL_INFRA_APPS, "apply_yaml")
    def test_production_app_of_apps_tracks_main(
        self,
        apply_yaml,
        _command_run,
    ) -> None:
        with patch.dict(INSTALL_INFRA_APPS.os.environ, {"STAGE": "production"}, clear=True):
            INSTALL_INFRA_APPS.install_argocd({})

        application = yaml.safe_load(apply_yaml.call_args.args[0])
        self.assertEqual(
            application["spec"]["source"]["targetRevision"],
            "main",
        )


class InitialAdminSecretTests(unittest.TestCase):
    @patch.object(INSTALL_INFRA_APPS, "create_secret")
    @patch.object(INSTALL_INFRA_APPS, "read_secret_value", return_value="existing-password")
    def test_reuses_existing_random_admin_password(
        self,
        _read_secret_value,
        create_secret,
    ) -> None:
        password = INSTALL_INFRA_APPS.ensure_random_password(
            "observability",
            {},
        )

        self.assertEqual(password, "existing-password")
        create_secret.assert_called_once_with(
            "initial-admin-secret",
            "observability",
            {"username": "admin", "password": "existing-password"},
            {},
        )

    @patch.object(INSTALL_INFRA_APPS.secrets, "token_urlsafe", return_value="generated-password")
    @patch.object(INSTALL_INFRA_APPS, "create_secret")
    @patch.object(INSTALL_INFRA_APPS, "read_secret_value", return_value=None)
    def test_generates_admin_password_in_kubernetes(
        self,
        _read_secret_value,
        create_secret,
        token_urlsafe,
    ) -> None:
        password = INSTALL_INFRA_APPS.ensure_random_password(
            "observability",
            {},
        )

        self.assertEqual(password, "generated-password")
        token_urlsafe.assert_called_once_with(32)
        create_secret.assert_called_once_with(
            "initial-admin-secret",
            "observability",
            {"username": "admin", "password": "generated-password"},
            {},
        )

    @patch.object(INSTALL_INFRA_APPS, "create_secret")
    @patch.object(INSTALL_INFRA_APPS, "ensure_random_password", return_value="keycloak-password")
    @patch.object(
        INSTALL_INFRA_APPS,
        "ensure_secret_password",
        side_effect=[
            "database-password",
            "manager-password",
            "manager-postgres-password",
        ],
    )
    @patch.object(INSTALL_INFRA_APPS, "ensure_namespace")
    def test_keycloak_admin_password_is_not_read_from_codespaces(
        self,
        _ensure_namespace,
        ensure_secret_password,
        ensure_random_password,
        create_secret,
    ) -> None:
        environment = {
            "JWK_PROVISIONER_PASSWORD": "jwk-password",
            "ZONE": "example.com",
            "CLOUDFLARE_ACCESS_TOKEN": "cloudflare-token",
            "AWS_REGION": "ap-northeast-1",
            "SMTP_USER_NAME": "smtp-user",
            "SMTP_PASSWORD": "smtp-password",
            "KEYCLOAK_RECAPTCHA_SITE_KEY": "site-key",
            "KEYCLOAK_RECAPTCHA_SECRET_KEY": "secret-key",
            "STEP_CA_URL": "https://ca.example.com",
            "STEP_CA_FINGERPRINT": "fingerprint",
            "JWK_KID": "kid",
        }
        with patch.dict(INSTALL_INFRA_APPS.os.environ, environment, clear=True), patch.object(
            INSTALL_INFRA_APPS,
            "resolve_cloudflare_zone_id",
            return_value="zone-id",
        ):
            INSTALL_INFRA_APPS.configure_manager_secrets({})

        self.assertEqual(
            ensure_secret_password.call_args_list,
            [
                unittest.mock.call(
                    "keycloak-db",
                    "identity",
                    "password",
                    {},
                    disallowed={"keycloak-password"},
                    fallback=("keycloak-admin", "password"),
                ),
                unittest.mock.call("manager-db", "manager", "password", {}),
                unittest.mock.call(
                    "manager-db",
                    "manager",
                    "postgres-password",
                    {},
                    disallowed={"manager-password"},
                ),
            ],
        )
        ensure_random_password.assert_called_once_with(
            "identity",
            {},
            fallback=("keycloak-admin", "admin-password"),
        )
        create_secret.assert_any_call(
            "initial-admin-secret",
            "spn",
            {"username": "admin", "password": "keycloak-password"},
            {},
        )

    @patch.object(INSTALL_INFRA_APPS.time, "sleep")
    @patch.object(INSTALL_INFRA_APPS.subprocess, "run")
    def test_apply_retries_kubernetes_api_timeout(
        self,
        subprocess_run,
        sleep,
    ) -> None:
        subprocess_run.side_effect = [
            Mock(
                returncode=1,
                stderr="TLS handshake timeout",
                stdout="",
            ),
            Mock(returncode=0, stderr="", stdout="secret configured"),
        ]

        INSTALL_INFRA_APPS.apply_yaml("kind: Secret\n", {}, attempts=2)

        self.assertEqual(subprocess_run.call_count, 2)
        sleep.assert_called_once_with(1)

    @patch.object(INSTALL_INFRA_APPS.time, "sleep")
    @patch.object(INSTALL_INFRA_APPS.subprocess, "run")
    def test_apply_does_not_retry_validation_errors(
        self,
        subprocess_run,
        sleep,
    ) -> None:
        subprocess_run.return_value = Mock(
            returncode=1,
            stderr="Secret is invalid: metadata.name is required",
            stdout="",
        )

        with self.assertRaisesRegex(RuntimeError, "kubectl apply failed"):
            INSTALL_INFRA_APPS.apply_yaml("kind: Secret\n", {}, attempts=2)

        subprocess_run.assert_called_once()
        sleep.assert_not_called()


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

    @patch.object(INSTALL_INFRA_APPS.subprocess, "run")
    def test_wait_reports_child_missing_from_parent_revision(
        self,
        subprocess_run,
    ) -> None:
        subprocess_run.side_effect = [
            Mock(
                returncode=1,
                stdout="",
                stderr=(
                    'Error from server (NotFound): applications.argoproj.io '
                    '"step-issuer" not found'
                ),
            ),
            Mock(
                returncode=0,
                stdout=json.dumps(
                    {
                        "status": {
                            "sync": {
                                "revision": "067d4a417781639b052b4e72a4837d8fd5b03dc6"
                            }
                        }
                    }
                ),
                stderr="",
            ),
        ]

        with self.assertRaisesRegex(
            RuntimeError,
            "step-issuer is not present in revision "
            "067d4a417781639b052b4e72a4837d8fd5b03dc6",
        ):
            INSTALL_INFRA_APPS.wait_for_argocd_application("step-issuer", {})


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
        upstreams = [
            rule["action"]["upstream"]
            for rule in realm["routingChains"][0]["rules"]
        ]
        self.assertEqual(
            upstreams,
            [
                "http://keycloak.identity.svc.cluster.local:80",
                "http://spn-manager.spn.svc.cluster.local:80",
            ],
        )

    @patch.object(INSTALL_INFRA_APPS, "create_secret")
    @patch.object(
        INSTALL_INFRA_APPS,
        "read_secret_text",
        return_value="-----BEGIN CERTIFICATE-----\nTLS\n-----END CERTIFICATE-----",
    )
    @patch.object(INSTALL_INFRA_APPS.urllib.request, "urlopen")
    @patch.object(INSTALL_INFRA_APPS.subprocess, "run")
    def test_existing_inventory_master_route_gets_explicit_ports(
        self,
        subprocess_run,
        urlopen,
        _read_secret_text,
        create_secret,
    ) -> None:
        realm = INSTALL_INFRA_APPS.new_master_realm("example.com")
        for rule in realm["routingChains"][0]["rules"]:
            rule["action"]["upstream"] = rule["action"]["upstream"].removesuffix(":80")
        encoded = base64.b64encode(
            yaml.safe_dump({"realms": [realm]}).encode()
        ).decode()
        subprocess_run.return_value = Mock(
            returncode=0,
            stdout=encoded,
            stderr="",
        )
        urlopen.return_value.__enter__.return_value.read.return_value = (
            b"-----BEGIN CERTIFICATE-----\nCA\n-----END CERTIFICATE-----\n"
        )

        with patch.dict(
            INSTALL_INFRA_APPS.os.environ,
            {"ZONE": "example.com", "STEP_CA_URL": "https://ca.example.com"},
            clear=True,
        ):
            INSTALL_INFRA_APPS.configure_spn_inventory({})

        document = yaml.safe_load(create_secret.call_args.args[2]["config.yaml"])
        self.assertEqual(
            [
                rule["action"]["upstream"]
                for rule in document["realms"][0]["routingChains"][0]["rules"]
            ],
            [
                "http://keycloak.identity.svc.cluster.local:80",
                "http://spn-manager.spn.svc.cluster.local:80",
            ],
        )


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


class ClusterIssuerTests(unittest.TestCase):
    @patch.object(INSTALL_INFRA_APPS, "apply_yaml")
    def test_uses_support_email_for_acme_registration(self, apply_yaml) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            rendered_directory = Path(temporary_directory)
            with (
                patch.object(INSTALL_INFRA_APPS, "RENDERED_DIR", rendered_directory),
                patch.dict(
                    INSTALL_INFRA_APPS.os.environ,
                    {
                        "STAGE": "production",
                        "STEP_CA_URL": "https://ca.example.com",
                        "SUPPORT_EMAIL": "ops@example.net",
                    },
                    clear=True,
                ),
            ):
                INSTALL_INFRA_APPS.render_issuer({})

        issuer = yaml.safe_load(apply_yaml.call_args.args[0])
        self.assertEqual(issuer["spec"]["acme"]["email"], "ops@example.net")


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
