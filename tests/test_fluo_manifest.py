import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent.parent
FLUO_APPLICATION = ROOT / "argocd" / "apps" / "fluo.yaml"


class FluoApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = yaml.safe_load(
            FLUO_APPLICATION.read_text(encoding="utf-8")
        )

    def test_operator_can_run_while_single_node_is_cordoned(self) -> None:
        patches = self.application["spec"]["source"]["kustomize"]["patches"]
        operator_patch = next(
            patch
            for patch in patches
            if patch["target"]["kind"] == "Deployment"
            and patch["target"]["name"] == "flatcar-linux-update-operator"
        )
        operations = yaml.safe_load(operator_patch["patch"])

        self.assertIn(
            {
                "op": "add",
                "path": "/spec/template/spec/tolerations/-",
                "value": {
                    "key": "node.kubernetes.io/unschedulable",
                    "operator": "Exists",
                    "effect": "NoSchedule",
                },
            },
            operations,
        )


if __name__ == "__main__":
    unittest.main()
