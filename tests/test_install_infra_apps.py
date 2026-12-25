import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "install-infra-apps.py"
SPEC = importlib.util.spec_from_file_location(
    "scripts.install_infra_apps",
    SCRIPT_PATH,
)
assert SPEC is not None and SPEC.loader is not None
INSTALL_INFRA_APPS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(INSTALL_INFRA_APPS)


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
