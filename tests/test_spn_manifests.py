import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent.parent


class SpnManifestTests(unittest.TestCase):
    def documents(self, relative_path: str) -> list[dict]:
        return list(
            yaml.safe_load_all((ROOT / relative_path).read_text(encoding="utf-8"))
        )

    def test_gateway_exposes_fixed_https_node_port(self) -> None:
        service = next(
            document
            for document in self.documents("k8s/spn/gateway.yaml")
            if document.get("kind") == "Service"
        )

        self.assertEqual(service["spec"]["type"], "NodePort")
        https = next(
            port for port in service["spec"]["ports"] if port["name"] == "https"
        )
        self.assertEqual(https["port"], 443)
        self.assertEqual(https["nodePort"], 443)
        self.assertEqual(https["targetPort"], "https")

    def test_inventory_uses_runtime_generated_secret(self) -> None:
        stateful_set = next(
            document
            for document in self.documents("k8s/spn/inventory.yaml")
            if document.get("kind") == "StatefulSet"
        )
        config_volume = next(
            volume
            for volume in stateful_set["spec"]["template"]["spec"]["volumes"]
            if volume["name"] == "config"
        )

        self.assertEqual(config_volume["secret"]["secretName"], "spn-inventory-config")

    def test_manager_has_least_privilege_spn_role(self) -> None:
        role = next(
            document
            for document in self.documents("k8s/manager/resources.yaml")
            if document.get("kind") == "Role"
        )

        resources = {
            resource
            for rule in role["rules"]
            for resource in rule["resources"]
        }
        self.assertEqual(
            resources,
            {"deployments", "services", "certificates", "secrets"},
        )

    def test_management_consoles_use_unified_admin_secret(self) -> None:
        grafana = yaml.safe_load(
            (ROOT / "argocd/apps/grafana.yaml").read_text(encoding="utf-8")
        )
        keycloak = yaml.safe_load(
            (ROOT / "argocd/apps/keycloak.yaml").read_text(encoding="utf-8")
        )
        manager = next(
            document
            for document in self.documents("k8s/manager/resources.yaml")
            if document.get("kind") == "Deployment"
        )

        grafana_values = grafana["spec"]["source"]["helm"]["values"]
        keycloak_values = keycloak["spec"]["source"]["helm"]["values"]
        manager_environment = {
            variable["name"]: variable
            for variable in manager["spec"]["template"]["spec"]["containers"][0]["env"]
        }
        self.assertIn("existingSecret: initial-admin-secret", grafana_values)
        self.assertIn("existingSecret: initial-admin-secret", keycloak_values)
        self.assertEqual(
            manager_environment["KEYCLOAK_ADMIN_PASSWORD"]["valueFrom"]["secretKeyRef"],
            {"name": "initial-admin-secret", "key": "password"},
        )

    def test_keycloak_uses_available_legacy_images(self) -> None:
        keycloak = yaml.safe_load(
            (ROOT / "argocd/apps/keycloak.yaml").read_text(encoding="utf-8")
        )
        values = yaml.safe_load(keycloak["spec"]["source"]["helm"]["values"])

        self.assertEqual(values["image"]["repository"], "bitnamilegacy/keycloak")
        self.assertEqual(
            values["postgresql"]["image"]["repository"],
            "bitnamilegacy/postgresql",
        )
        self.assertTrue(values["global"]["security"]["allowInsecureImages"])
        self.assertEqual(values["httpRelativePath"], "/auth/")
        self.assertEqual(
            values["extraVolumeMounts"][0]["mountPath"],
            "/opt/bitnami/keycloak/themes/ztnaas/login",
        )
        self.assertEqual(
            values["extraVolumes"][0]["configMap"]["items"][1],
            {
                "key": "messages_ja.properties",
                "path": "messages/messages_ja.properties",
            },
        )
        self.assertIn(
            "doRegister=新規テナントオーナ登録",
            values["extraDeploy"][0]["data"]["messages_ja.properties"],
        )

    def test_email_routing_uses_zone_apex_without_explicit_name(self) -> None:
        email_tf = (ROOT / "terraform/email.tf").read_text(encoding="utf-8")
        dns_resource = email_tf.split(
            'resource "cloudflare_email_routing_dns" "support" {', 1
        )[1].split("}", 1)[0]

        self.assertIn("zone_id = var.cloudflare_zone_id", dns_resource)
        self.assertNotIn("name", dns_resource)


if __name__ == "__main__":
    unittest.main()
