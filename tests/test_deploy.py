import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "deploy.py"
SPEC = importlib.util.spec_from_file_location("scripts.deploy", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
DEPLOY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DEPLOY)


class DeploySsmActivationTests(unittest.TestCase):
    @patch.object(DEPLOY, "run")
    def test_rotates_every_activation_before_nodes_are_replaced(self, command_run) -> None:
        environment = {"AWS_REGION": "ap-northeast-1"}

        DEPLOY.replace_ssm_activations(environment, 3)

        command_run.assert_called_once_with(
            [
                "terraform",
                "apply",
                "-auto-approve",
                "-target=aws_ssm_activation.node",
                "-replace=aws_ssm_activation.node[0]",
                "-replace=aws_ssm_activation.node[1]",
                "-replace=aws_ssm_activation.node[2]",
            ],
            cwd=DEPLOY.TERRAFORM_DIR,
            environment=environment,
        )


if __name__ == "__main__":
    unittest.main()
