import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from manager.app.auth import current_user
from manager.app.database import Base, get_session
from manager.app.main import app


class ManagerApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.engine = create_engine(f"sqlite:///{self.directory.name}/manager.db")
        Base.metadata.create_all(self.engine)

        def session_override():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_session] = session_override
        app.dependency_overrides[current_user] = lambda: {
            "sub": "owner-1",
            "iss": "https://identity.example.com/auth/realms/master",
            "realm_access": {"roles": ["TenantOwner"]},
        }
        self.client = TestClient(app)

        self.environment = {
            "DATABASE_URL": "sqlite:///:memory:",
            "KEYCLOAK_ADMIN_USER": "admin",
            "KEYCLOAK_ADMIN_PASSWORD": "password",
            "OIDC_ISSUER": "https://identity.example.com/realms/master",
            "OIDC_JWKS_URL": "http://keycloak/realms/master/certs",
            "ZONE": "example.com",
            "CLOUDFLARE_ACCESS_TOKEN": "token",
            "CLOUDFLARE_ZONE_ID": "zone-id",
            "STAGE": "staging",
            "STEP_CA_URL": "https://ca.example.com",
            "STEP_CA_FINGERPRINT": "fingerprint",
            "JWK_KID": "kid",
        }

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.directory.cleanup()

    def request(self, method: str, path: str, **kwargs):
        with patch.dict(os.environ, self.environment, clear=True):
            return self.client.request(method, path, **kwargs)

    @patch("manager.app.main.StepCaClient")
    @patch("manager.app.main.InventoryClient")
    @patch("manager.app.main.KeycloakClient")
    def test_creates_and_lists_tenant(self, keycloak, inventory, step_ca) -> None:
        keycloak.return_value.create_realm = Mock()
        inventory.return_value.create_realm = Mock()
        step_ca.return_value.realm_ca_certificate.return_value = "CA"

        response = self.request(
            "POST",
            "/api/v1/tenants",
            json={"name": "acme", "title": "Acme"},
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["owner_subject"], "owner-1")
        keycloak.return_value.create_realm.assert_called_once_with("acme", "Acme")
        inventory.return_value.create_realm.assert_called_once()
        self.assertEqual(self.request("GET", "/api/v1/tenants").json()[0]["name"], "acme")

    @patch("manager.app.main.CloudflareClient")
    @patch("manager.app.main.KubernetesClient")
    @patch("manager.app.main.StepCaClient")
    @patch("manager.app.main.InventoryClient")
    @patch("manager.app.main.KeycloakClient")
    def test_creates_bff_with_oidc_and_spn_consumer(
        self, keycloak, inventory, step_ca, kubernetes, cloudflare
    ) -> None:
        step_ca.return_value.realm_ca_certificate.return_value = "CA"
        inventory.return_value.create_realm = Mock()
        inventory.return_value.create_service = Mock()
        inventory.return_value.update_service = Mock()
        inventory.return_value.create_bff = Mock()
        keycloak.return_value.create_bff_client.return_value = (
            "ztnaas-bff-admin", "secret"
        )
        kubernetes.return_value.create_bff_consumer.return_value = (
            "http://spn-bff-admin.spn.svc.cluster.local:9090",
            "certificate",
            "key",
        )
        self.request(
            "POST",
            "/api/v1/tenants",
            json={"name": "acme", "title": "Acme"},
        )
        service_id = self.request(
            "POST",
            "/api/v1/tenants/acme/services",
            json={"name": "dashboard", "title": "Dashboard"},
        ).json()["id"]

        response = self.request(
            "POST",
            "/api/v1/tenants/acme/bffs",
            json={
                "name": "admin",
                "service_id": service_id,
                "common_name": "admin-bff.clients.example.com",
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["hostname"], "admin.acme-on.example.com")
        keycloak.return_value.create_bff_client.assert_called_once()
        kubernetes.return_value.create_bff_consumer.assert_called_once_with(
            "admin", "admin-bff.clients.example.com", "admin.acme-on.example.com"
        )
        inventory.return_value.create_bff.assert_called_once()
        cloudflare.return_value.create_cname.assert_called_once_with(
            "admin.acme-on.example.com",
            "spn-manager.master-on.example.com",
        )

    @patch("manager.app.main.StepCaClient")
    @patch("manager.app.main.InventoryClient")
    @patch("manager.app.main.KeycloakClient")
    def test_user_invite_disable_and_delete(self, keycloak, inventory, step_ca) -> None:
        step_ca.return_value.realm_ca_certificate.return_value = "CA"
        inventory.return_value.create_realm = Mock()
        self.request(
            "POST",
            "/api/v1/tenants",
            json={"name": "acme", "title": "Acme"},
        )
        keycloak.return_value.list_users.return_value = []

        invite = self.request(
            "POST",
            "/api/v1/tenants/acme/users/invite",
            json={
                "email": "user@example.com",
                "role": "TenantUser",
                "redirect_uri": "https://manager.example.com/login",
            },
        )
        disable = self.request(
            "PATCH",
            "/api/v1/tenants/acme/users/user-1",
            json={"enabled": False},
        )
        delete = self.request(
            "DELETE",
            "/api/v1/tenants/acme/users/user-1",
        )

        self.assertEqual(invite.status_code, 202)
        self.assertEqual(disable.status_code, 200)
        self.assertEqual(delete.status_code, 204)
        keycloak.return_value.create_user.assert_called_once()
        keycloak.return_value.update_user.assert_called_once_with(
            "acme", "user-1", False
        )
        keycloak.return_value.delete_user.assert_called_once_with(
            "acme", "user-1"
        )

    @patch("manager.app.main.StepCaClient")
    @patch("manager.app.main.InventoryClient")
    @patch("manager.app.main.KeycloakClient")
    def test_service_provider_and_jwt_flow(self, _keycloak, inventory, step_ca) -> None:
        step_ca.return_value.realm_ca_certificate.return_value = "CA"
        step_ca.return_value.issue_jwt.return_value = "one-time-token"
        step_ca.return_value.root_fingerprint.return_value = "fingerprint"
        inventory.return_value.create_realm = Mock()
        inventory.return_value.create_service = Mock()
        inventory.return_value.update_service = Mock()
        self.request(
            "POST",
            "/api/v1/tenants",
            json={"name": "acme", "title": "Acme"},
        )
        service_response = self.request(
            "POST",
            "/api/v1/tenants/acme/services",
            json={"name": "www", "title": "Website"},
        )
        self.assertEqual(service_response.status_code, 201)
        service_id = service_response.json()["id"]

        provider_response = self.request(
            "POST",
            f"/api/v1/tenants/acme/services/{service_id}/providers",
            json={
                "name": "www-primary",
                "common_name": "provider-www.clients.example.com",
            },
        )

        self.assertEqual(provider_response.status_code, 201)
        self.assertEqual(provider_response.json()["token"], "one-time-token")
        self.assertEqual(provider_response.json()["root_ca_fingerprint"], "fingerprint")
        inventory.return_value.update_service.assert_called_once()

    @patch("manager.app.clients.subprocess.run")
    @patch("manager.app.clients.httpx.get")
    def test_fetches_encrypted_jwk_from_step_ca(self, http_get, command_run) -> None:
        from manager.app.clients import StepCaClient
        from manager.app.config import Settings

        http_get.return_value = Mock(
            status_code=200,
            json=Mock(return_value={"key": "encrypted-key"}),
        )
        command_run.return_value = Mock(returncode=0, stdout="token\n")
        with tempfile.TemporaryDirectory() as directory:
            password_file = Path(directory) / "password"
            password_file.write_text("password", encoding="utf-8")
            settings = Settings.model_validate(
                {
                    **self.environment,
                    "JWK_PROVISIONER_PASSWORD_FILE": str(password_file),
                }
            )
            token = StepCaClient(settings).issue_jwt("provider.example.com")

        self.assertEqual(token, "token")
        http_get.assert_called_once_with(
            "https://ca.example.com/provisioners/kid/encrypted-key",
            timeout=20,
        )
        self.assertIn("--key", command_run.call_args.args[0])

    @patch("manager.app.main.KeycloakClient")
    def test_orphan_user_can_delete_own_keycloak_profile(self, keycloak) -> None:
        app.dependency_overrides[current_user] = lambda: {
            "sub": "orphan-1",
            "iss": "https://identity.example.com/auth/realms/acme",
            "realm_access": {"roles": []},
        }

        response = self.request("DELETE", "/api/v1/profile")

        self.assertEqual(response.status_code, 204)
        keycloak.return_value.delete_user.assert_called_once_with(
            "acme", "orphan-1"
        )

    def test_reserves_master_tenant_name(self) -> None:
        response = self.request(
            "POST",
            "/api/v1/tenants",
            json={"name": "master", "title": "Reserved"},
        )
        self.assertEqual(response.status_code, 422)

    @patch("manager.app.main.StepCaClient")
    @patch("manager.app.main.InventoryClient")
    @patch("manager.app.main.KeycloakClient")
    def test_master_tenant_owner_does_not_need_refreshed_role(
        self, keycloak, inventory, step_ca
    ) -> None:
        app.dependency_overrides[current_user] = lambda: {
            "sub": "owner-1",
            "iss": "https://identity.example.com/auth/realms/master",
            "realm_access": {"roles": []},
        }
        step_ca.return_value.realm_ca_certificate.return_value = "CA"
        self.request(
            "POST",
            "/api/v1/tenants",
            json={"name": "acme", "title": "Acme"},
        )

        response = self.request(
            "POST",
            "/api/v1/tenants/acme/services",
            json={"name": "www", "title": "Website"},
        )

        self.assertEqual(response.status_code, 201)
        inventory.return_value.create_service.assert_called_once()
        keycloak.return_value.create_realm.assert_called_once()

    @patch("manager.app.main.StepCaClient")
    @patch("manager.app.main.InventoryClient")
    @patch("manager.app.main.KeycloakClient")
    def test_tenant_realm_token_cannot_access_another_tenant(
        self, _keycloak, inventory, step_ca
    ) -> None:
        step_ca.return_value.realm_ca_certificate.return_value = "CA"
        self.request(
            "POST",
            "/api/v1/tenants",
            json={"name": "acme", "title": "Acme"},
        )
        app.dependency_overrides[current_user] = lambda: {
            "sub": "tenant-owner",
            "iss": "https://identity.example.com/auth/realms/other",
            "realm_access": {"roles": ["TenantOwner"]},
        }

        response = self.request("GET", "/api/v1/tenants/acme/services")

        self.assertEqual(response.status_code, 403)
        inventory.return_value.create_realm.assert_called_once()

    @patch("manager.app.main.KeycloakClient")
    def test_public_config_ensures_master_manager_client(self, keycloak) -> None:
        response = self.request("GET", "/api/v1/config")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["client_id"], "ztnaas-manager")
        keycloak.return_value.ensure_manager_client.assert_called_once_with("master")

    @patch("manager.app.clients.KeycloakClient.request")
    def test_keycloak_manager_client_allows_logout_redirect(self, request) -> None:
        from manager.app.clients import KeycloakClient
        from manager.app.config import Settings

        request.side_effect = [
            {"realm": "master", "registrationAllowed": True},
            [{
                "id": "client-id",
                "redirectUris": ["https://spn-manager.master-on.example.com/callback"],
                "webOrigins": ["https://spn-manager.master-on.example.com"],
                "attributes": {"pkce.code.challenge.method": "S256"},
            }],
            None,
        ]
        settings = Settings.model_validate(
            {
                **self.environment,
                "MANAGER_PUBLIC_URL": "https://spn-manager.master-on.example.com",
            }
        )

        KeycloakClient(settings).ensure_manager_client("master")

        update = request.call_args_list[-1]
        self.assertEqual(update.args[0], "PUT")
        self.assertIn(
            "https://spn-manager.master-on.example.com/",
            update.args[2]["redirectUris"],
        )
        self.assertEqual(
            update.args[2]["attributes"]["post.logout.redirect.uris"],
            "https://spn-manager.master-on.example.com/",
        )


if __name__ == "__main__":
    unittest.main()
