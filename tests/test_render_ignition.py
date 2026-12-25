import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from scripts.common import assume_role_environment, resolve_vultr_flatcar_os_id, run
from scripts.deploy import (
    CONTROL_TARGETS,
    build_node_contexts,
    desired_node_count,
    replace_initial_node,
)
from scripts.render_ignition import NodeContext, render_butane


class RenderIgnitionTests(unittest.TestCase):
    def render(self, index: int, stage: str = "staging") -> dict:
        rendered = render_butane(
            NodeContext(
                index=index,
                public_ip="",
                internal_ip="10.42.0.3",
                activation_id="activation-id",
                activation_code="activation-code",
            ),
            init_ip="10.42.0.11",
            cluster_token="cluster-token",
            node_count=3,
            stage=stage,
            zone="example.com",
            aws_region="ap-northeast-1",
        )
        return yaml.safe_load(rendered)

    def file_contents(self, configuration: dict, path: str) -> str:
        files = configuration["storage"]["files"]
        return next(item["contents"]["inline"] for item in files if item["path"] == path)

    def test_initial_node_starts_new_etcd_cluster(self) -> None:
        configuration = self.render(0)
        k3s = self.file_contents(configuration, "/etc/rancher/k3s/config.yaml")
        self.assertIn("cluster-init: true", k3s)
        self.assertNotIn("server:", k3s)
        self.assertNotIn("10.42.0.11", k3s)

    def test_joining_node_uses_initial_private_address(self) -> None:
        configuration = self.render(1)
        k3s = self.file_contents(configuration, "/etc/rancher/k3s/config.yaml")
        self.assertIn('server: "https://10.42.0.11:6443"', k3s)
        self.assertNotIn("cluster-init:", k3s)

    def test_ssm_agent_registers_hybrid_activation_on_the_host(self) -> None:
        configuration = self.render(0)
        activation_environment = self.file_contents(
            configuration,
            "/etc/amazon/ssm/ssm-activation.env",
        )
        self.assertEqual(
            activation_environment.splitlines(),
            [
                "SSM_ACTIVATION_CODE=activation-code",
                "SSM_ACTIVATION_ID=activation-id",
                "AWS_REGION=ap-northeast-1",
            ],
        )
        activation_file = next(
            item
            for item in configuration["storage"]["files"]
            if item["path"] == "/etc/amazon/ssm/ssm-activation.env"
        )
        self.assertEqual(activation_file["mode"], 0o600)

    def test_k3s_uses_the_vpc_address_from_vultr_metadata(self) -> None:
        configuration = self.render(1)
        internal_ip = next(
            item
            for item in configuration["storage"]["files"]
            if item["path"] == "/var/lib/ztnaas/internal-ip"
        )
        self.assertEqual(
            internal_ip["contents"]["source"],
            "http://169.254.169.254/v1/interfaces/1/ipv4/address",
        )
        vpc_network = self.file_contents(
            configuration,
            "/etc/systemd/network/10-vpc.network",
        )
        self.assertIn("Name=eth1", vpc_network)
        self.assertIn("Address=10.42.0.3/24", vpc_network)
        k3s = next(
            unit
            for unit in configuration["systemd"]["units"]
            if unit["name"] == "k3s.service"
        )
        dropin = k3s["dropins"][0]["contents"]
        self.assertIn("--node-ip", dropin)
        self.assertIn("--arg-file=/var/lib/ztnaas/internal-ip", dropin)

    def test_ssm_agent_is_installed_as_a_host_sysext(self) -> None:
        configuration = self.render(0)
        files = configuration["storage"]["files"]
        ssm_sysext = next(
            item
            for item in files
            if item["path"] == "/etc/extensions/amazon-ssm-agent.raw"
        )
        self.assertEqual(
            ssm_sysext["contents"]["source"],
            "https://github.com/ops-frontier/ssm-agent-sysext/releases/"
            "download/latest/amazon-ssm-agent.raw",
        )

        links = {
            item["path"]: item["target"]
            for item in configuration["storage"]["links"]
        }
        self.assertEqual(
            links[
                "/etc/systemd/system/multi-user.target.wants/ssm-register.service"
            ],
            "/usr/lib/systemd/system/ssm-register.service",
        )
        self.assertEqual(
            links[
                "/etc/systemd/system/multi-user.target.wants/"
                "amazon-ssm-agent.service"
            ],
            "/usr/lib/systemd/system/amazon-ssm-agent.service",
        )
        self.assertNotIn(
            "/var/lib/rancher/k3s/agent/pod-manifests/amazon-ssm-agent.yaml",
            [item["path"] for item in files],
        )

    def test_ignition_replaces_managed_paths(self) -> None:
        configuration = self.render(0)
        files = configuration["storage"]["files"]
        links = configuration["storage"]["links"]

        self.assertTrue(all(item["overwrite"] for item in files))
        self.assertTrue(all(item["overwrite"] for item in links))

    def test_console_password_hash_configures_core_user(self) -> None:
        password_hash = "$6$testsalt$N8mYwQ5yQ3qJb7sX"
        rendered = render_butane(
            NodeContext(0, "", "", "id", "code"),
            init_ip="10.42.0.11",
            cluster_token="token",
            node_count=1,
            stage="staging",
            zone="example.com",
            aws_region="ap-northeast-1",
            console_password_hash=password_hash,
        )
        configuration = yaml.safe_load(rendered)

        self.assertEqual(
            configuration["passwd"]["users"][0],
            {"name": "core", "password_hash": password_hash},
        )

    def test_console_password_hash_rejects_plaintext(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "SHA-512-crypt"):
            render_butane(
                NodeContext(0, "", "", "id", "code"),
                init_ip="10.42.0.11",
                cluster_token="token",
                node_count=1,
                stage="staging",
                zone="example.com",
                aws_region="ap-northeast-1",
                console_password_hash="plaintext-password",
            )

    def test_production_masks_automatic_os_updates(self) -> None:
        production = self.render(0, "production")
        update_engine = next(
            unit
            for unit in production["systemd"]["units"]
            if unit["name"] == "update-engine.service"
        )
        self.assertTrue(update_engine["mask"])
        self.assertNotIn("enabled", update_engine)

    def test_staging_enables_automatic_os_updates(self) -> None:
        staging = self.render(0, "staging")
        update_engine = next(
            unit
            for unit in staging["systemd"]["units"]
            if unit["name"] == "update-engine.service"
        )
        self.assertTrue(update_engine["enabled"])
        self.assertNotIn("mask", update_engine)


class DeploymentShapeTests(unittest.TestCase):
    @patch("scripts.common.run")
    @patch("scripts.common.require_command")
    @patch("scripts.common.getpass.getpass", return_value="123456")
    def test_assume_role_uses_mfa(
        self,
        getpass,
        require_command,
        command_run,
    ) -> None:
        command_run.return_value = Mock(
            stdout=json.dumps(
                {
                    "Credentials": {
                        "AccessKeyId": "temporary-access-key",
                        "SecretAccessKey": "temporary-secret-key",
                        "SessionToken": "temporary-session-token",
                    }
                }
            )
        )
        with patch.dict(
            os.environ,
            {
                "AWS_ROLE_ARN": (
                    "arn:aws:iam::123456789012:role/SSMAgentProvisioner"
                ),
                "AWS_REGION": "ap-northeast-1",
                "AWS_MFA_SERIAL": (
                    "arn:aws:iam::123456789012:mfa/codespace-access"
                ),
            },
            clear=True,
        ):
            environment = assume_role_environment()

        command = command_run.call_args.args[0]
        self.assertEqual(environment["AWS_ACCESS_KEY_ID"], "temporary-access-key")
        self.assertEqual(command[command.index("--token-code") + 1], "123456")
        self.assertIn(
            "arn:aws:iam::123456789012:mfa/codespace-access",
            command,
        )
        getpass.assert_called_once_with("AWS MFA one-time code: ")
        require_command.assert_called_once_with("aws")

    @patch("scripts.common.require_command")
    def test_assume_role_rejects_an_iam_user_arn(self, require_command) -> None:
        with (
            patch.dict(
                os.environ,
                {
                    "AWS_ROLE_ARN": (
                        "arn:aws:iam::123456789012:user/codespace-access"
                    )
                },
                clear=True,
            ),
            self.assertRaisesRegex(RuntimeError, "must be an IAM role ARN"),
        ):
            assume_role_environment()

        require_command.assert_called_once_with("aws")

    @patch("scripts.common.subprocess.run")
    def test_run_redacts_mfa_token_from_logs(self, subprocess_run) -> None:
        subprocess_run.return_value = Mock()
        with self.assertLogs(level="INFO") as logs:
            run(["aws", "sts", "assume-role", "--token-code", "123456"])

        output = "\n".join(logs.output)
        self.assertIn("<redacted>", output)
        self.assertNotIn("123456", output)

    @patch("scripts.common.request_json")
    def test_flatcar_os_id_is_resolved_from_vultr_metadata(self, request_json) -> None:
        request_json.return_value = {
            "os": [
                {
                    "id": 2075,
                    "name": "Flatcar Container Linux LTS x64",
                    "family": "flatcar",
                    "arch": "x64",
                },
                {
                    "id": 2077,
                    "name": "Flatcar Container Linux Stable x64",
                    "family": "flatcar",
                    "arch": "x64",
                },
            ]
        }
        with patch.dict(os.environ, {"VULTR_API_KEY": "test-key"}, clear=True):
            self.assertEqual(resolve_vultr_flatcar_os_id(), "2077")

        request_json.assert_called_once_with(
            "https://api.vultr.com/v2/os?per_page=500",
            bearer_token="test-key",
        )

    def test_deploy_script_supports_direct_execution(self) -> None:
        environment = os.environ.copy()
        environment["ZONE"] = ""
        script = Path(__file__).resolve().parent.parent / "scripts" / "deploy.py"

        result = subprocess.run(
            [sys.executable, str(script)],
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "Required environment variable is not set: ZONE",
            result.stderr,
        )
        self.assertNotIn("ImportError", result.stderr)

    def test_staging_has_one_node(self) -> None:
        self.assertEqual(desired_node_count("staging"), 1)

    def test_production_has_three_nodes(self) -> None:
        self.assertEqual(desired_node_count("production"), 3)

    def test_production_nodes_include_every_internal_ip(self) -> None:
        nodes = build_node_contexts(
            ["203.0.113.1", "203.0.113.2", "203.0.113.3"],
            ["10.42.0.3", "10.42.0.4", "10.42.0.5"],
            [
                {"id": "id-1", "code": "code-1"},
                {"id": "id-2", "code": "code-2"},
                {"id": "id-3", "code": "code-3"},
            ],
        )

        self.assertEqual(
            [node.internal_ip for node in nodes],
            ["10.42.0.3", "10.42.0.4", "10.42.0.5"],
        )

    def test_production_nodes_reject_empty_internal_ips(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "empty node address"):
            build_node_contexts(
                ["203.0.113.1"],
                [""],
                [{"id": "id-1", "code": "code-1"}],
            )

    def test_initial_apply_creates_cluster_token_before_reading_output(self) -> None:
        self.assertIn("random_password.cluster_token", CONTROL_TARGETS)

    @patch("scripts.deploy.run")
    def test_initial_node_is_replaced_instead_of_reinstalled(self, command_run) -> None:
        environment = {"TF_VAR_boot_nodes": "true"}

        replace_initial_node(environment)

        command_run.assert_called_once()
        self.assertEqual(
            command_run.call_args.args[0],
            [
                "terraform",
                "apply",
                "-auto-approve",
                "-replace=vultr_instance.node[0]",
            ],
        )
        self.assertIs(command_run.call_args.kwargs["environment"], environment)

    def test_k3s_sysext_is_versioned_and_linked(self) -> None:
        rendered = render_butane(
            NodeContext(0, "", "", "id", "code"),
            init_ip="10.42.0.11",
            cluster_token="token",
            node_count=1,
            stage="staging",
            zone="example.com",
            aws_region="ap-northeast-1",
        )
        configuration = yaml.safe_load(rendered)
        paths = [item["path"] for item in configuration["storage"]["files"]]
        self.assertIn(
            "/opt/extensions/k3s/k3s-v1.37.4+k3s1-x86-64.raw", paths
        )
        link = next(
            item
            for item in configuration["storage"]["links"]
            if item["path"] == "/etc/extensions/k3s.raw"
        )
        self.assertEqual(
            link["target"],
            "/opt/extensions/k3s/k3s-v1.37.4+k3s1-x86-64.raw",
        )


if __name__ == "__main__":
    unittest.main()
