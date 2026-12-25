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


class VectorApplicationTests(unittest.TestCase):
    def test_values_do_not_duplicate_chart_vector_log_env(self) -> None:
        application = yaml.safe_load(
            (ROOT / "argocd" / "apps" / "vector.yaml").read_text(
                encoding="utf-8"
            )
        )
        values = yaml.safe_load(application["spec"]["source"]["helm"]["values"])

        self.assertNotIn("env", values)
        self.assertEqual(values["image"]["base"], "debian")
        custom_config = values["customConfig"]
        self.assertEqual(
            custom_config["sinks"]["greptimedb_metrics"]["healthcheck"]["uri"],
            "http://greptimedb.observability.svc.cluster.local:4000/v1/health",
        )
        log_sink = custom_config["sinks"]["greptimedb_logs"]
        self.assertEqual(log_sink["type"], "loki")
        self.assertEqual(log_sink["path"], "/v1/loki/api/v1/push")
        self.assertEqual(
            log_sink["inputs"], ["kubernetes_logs", "host_journal"]
        )
        self.assertEqual(log_sink["labels"], {"source": "ztnaas"})
        self.assertEqual(
            log_sink["healthcheck"]["uri"],
            "http://greptimedb.observability.svc.cluster.local:4000/v1/health",
        )


if __name__ == "__main__":
    unittest.main()
