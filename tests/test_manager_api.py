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
            "AWS_REGION": "ap-northeast-1",
            "SMTP_USER_NAME": "smtp-user",
            "SMTP_PASSWORD": "smtp-password",
            "KEYCLOAK_RECAPTCHA_SITE_KEY": "site-key",
            "KEYCLOAK_RECAPTCHA_SECRET_KEY": "secret-key",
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
                "first_name": "Taro",
                "last_name": "Yamada",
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

    def test_rejects_invalid_invitation_email(self) -> None:
        response = self.request(
            "POST",
            "/api/v1/tenants/acme/users/invite",
            json={
                "email": "not-an-email",
                "first_name": "Taro",
                "last_name": "Yamada",
                "role": "TenantUser",
                "redirect_uri": "https://manager.example.com/login",
            },
        )

        self.assertEqual(response.status_code, 422)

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

    def test_profile_exposes_normalized_gravatar_url(self) -> None:
        app.dependency_overrides[current_user] = lambda: {
            "sub": "owner-1",
            "name": "Taro Yamada",
            "email": "  Taro@Example.com ",
            "iss": "https://identity.example.com/auth/realms/master",
            "realm_access": {"roles": ["TenantOwner"]},
        }

        response = self.request("GET", "/api/v1/me")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["gravatar_url"],
            "https://www.gravatar.com/avatar/"
            "3df36ef44a86ba6433126b5899410e5c"
            "d481163a0f05fa83eef3edf60abe58ac?s=64&d=404",
        )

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

        client = {
            "id": "client-id",
            "redirectUris": ["https://spn-manager.master-on.example.com/callback"],
            "webOrigins": ["https://spn-manager.master-on.example.com"],
            "attributes": {"pkce.code.challenge.method": "S256"},
        }

        def keycloak_response(_method, path, body=None):
            if path == "/realms/master":
                return {"realm": "master", "registrationAllowed": True}
            if path.startswith("/realms/master/users?username="):
                return [{
                    "id": "admin-id",
                    "username": "admin",
                    "emailVerified": True,
                    "requiredActions": [],
                }]
            if path.endswith("/roles/TenantOwner"):
                return {"id": "role-id", "name": "TenantOwner"}
            if path.endswith("/roles/default-roles-master/composites"):
                return [{"id": "role-id", "name": "TenantOwner"}]
            if path.endswith("/authentication/flows"):
                return [
                    {"alias": "ZTNaaS tenant owner registration"},
                    {"alias": "ZTNaaS browser passwordless"},
                ]
            if path.endswith(
                "/authentication/flows/"
                "ZTNaaS%20tenant%20owner%20registration/executions"
            ):
                return [
                    {
                        "id": "recaptcha",
                        "providerId": "registration-recaptcha-action",
                        "requirement": "REQUIRED",
                        "authenticationConfig": "recaptcha-config",
                    }
                ]
            if path.endswith(
                "/authentication/config/recaptcha-config"
            ):
                return {
                    "id": "recaptcha-config",
                    "alias": "ZTNaaS registration reCAPTCHA",
                    "config": {
                        "site.key": "site-key",
                        "secret.key": "secret-key",
                        "action": "register",
                        "invisible": "false",
                        "useRecaptchaNet": "false",
                    },
                }
            if path.endswith(
                "/authentication/flows/"
                "ZTNaaS%20browser%20passwordless/executions"
            ):
                return [
                    {
                        "id": "passkey",
                        "providerId": "webauthn-authenticator-passwordless",
                        "requirement": "ALTERNATIVE",
                    }
                ]
            if path.startswith("/realms/master/clients?clientId="):
                return [client]
            return None

        request.side_effect = keycloak_response
        settings = Settings.model_validate(
            {
                **self.environment,
                "MANAGER_PUBLIC_URL": "https://spn-manager.master-on.example.com",
            }
        )

        KeycloakClient(settings).ensure_manager_client("master")

        self.assertNotIn(
            "/realms/master/users/admin-id",
            [call.args[1] for call in request.call_args_list],
        )
        update = next(
            call
            for call in request.call_args_list
            if call.args[0] == "PUT"
            and call.args[1] == "/realms/master/clients/client-id"
        )
        self.assertIn(
            "https://spn-manager.master-on.example.com/",
            update.args[2]["redirectUris"],
        )
        self.assertEqual(
            update.args[2]["attributes"]["post.logout.redirect.uris"],
            "https://spn-manager.master-on.example.com/",
        )

    @patch("manager.app.clients.KeycloakClient.request")
    @patch("manager.app.clients.KeycloakClient.admin_token", return_value="token")
    @patch("manager.app.clients.httpx.post")
    def test_keycloak_invitation_registers_passkey_without_password(
        self, post, _admin_token, request
    ) -> None:
        from manager.app.clients import KeycloakClient
        from manager.app.config import Settings

        post.return_value = Mock(
            status_code=201,
            headers={"Location": "http://keycloak/admin/realms/acme/users/user-1"},
            text="",
        )
        request.return_value = {"id": "role-id", "name": "TenantUser"}
        settings = Settings.model_validate(self.environment)

        KeycloakClient(settings).create_user(
            "acme",
            "user@example.com",
            "Taro",
            "Yamada",
            "TenantUser",
            "https://spn-manager.master-on.example.com/",
        )

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["username"], "user@example.com")
        self.assertEqual(payload["email"], "user@example.com")
        self.assertEqual(payload["firstName"], "Taro")
        self.assertEqual(payload["lastName"], "Yamada")
        self.assertEqual(
            payload["requiredActions"],
            ["VERIFY_EMAIL", "webauthn-register-passwordless"],
        )
        execute_actions = next(
            call
            for call in request.call_args_list
            if "execute-actions-email" in call.args[1]
        )
        self.assertEqual(
            execute_actions.args[2],
            ["VERIFY_EMAIL", "webauthn-register-passwordless"],
        )
        self.assertIn("client_id=ztnaas-manager", execute_actions.args[1])

    def test_keycloak_smtp_and_identity_settings_use_email_username(self) -> None:
        from manager.app.clients import KeycloakClient
        from manager.app.config import Settings

        settings = Settings.model_validate({
            **self.environment,
            "SMTP_USER_NAME": "smtp-user",
            "SMTP_PASSWORD": "smtp-password",
        })
        client = KeycloakClient(settings)

        realm = client.realm_settings("master")
        smtp = realm["smtpServer"]
        self.assertTrue(realm["registrationAllowed"])
        self.assertTrue(realm["registrationEmailAsUsername"])
        self.assertFalse(realm["duplicateEmailsAllowed"])
        self.assertEqual(
            realm["attributes"]["frontendUrl"],
            "https://spn-manager.master-on.example.com/auth",
        )
        self.assertIn(
            "https://www.google.com",
            realm["browserSecurityHeaders"]["contentSecurityPolicy"],
        )
        self.assertEqual(smtp["from"], "support@example.com")
        self.assertEqual(smtp["replyTo"], "support@example.com")
        self.assertEqual(smtp["envelopeFrom"], "support@example.com")
        self.assertEqual(smtp["user"], "smtp-user")
        self.assertEqual(
            realm["webAuthnPolicyPasswordlessRequireResidentKey"],
            "Yes",
        )
        self.assertNotIn("recaptchaSiteKey", realm)
        self.assertNotIn("recaptchaSecret", realm)

    @patch("manager.app.clients.KeycloakClient.request")
    def test_keycloak_adds_missing_registration_recaptcha(self, request) -> None:
        from manager.app.clients import KeycloakClient
        from manager.app.config import Settings

        executions_reads = 0

        def keycloak_response(_method, path, body=None):
            nonlocal executions_reads
            if path.endswith("/authentication/flows"):
                return [{"alias": "ZTNaaS tenant owner registration"}]
            if path.endswith(
                "/authentication/flows/"
                "ZTNaaS%20tenant%20owner%20registration/executions"
            ):
                executions_reads += 1
                if executions_reads == 1:
                    return []
                return [{
                    "id": "recaptcha",
                    "providerId": "registration-recaptcha-action",
                    "requirement": "DISABLED",
                }]
            return None

        request.side_effect = keycloak_response
        client = KeycloakClient(Settings.model_validate(self.environment))

        client.ensure_registration_flow("master")

        self.assertTrue(any(
            call.args[0] == "POST"
            and call.args[1].endswith("/executions/execution")
            and call.args[2] == {"provider": "registration-recaptcha-action"}
            for call in request.call_args_list
        ))
        self.assertTrue(any(
            call.args[0] == "PUT"
            and call.args[2]["requirement"] == "REQUIRED"
            for call in request.call_args_list
            if call.args[0] == "PUT"
        ))
        recaptcha_config = next(
            call
            for call in request.call_args_list
            if call.args[0] == "POST"
            and call.args[1].endswith("/executions/recaptcha/config")
        )
        self.assertEqual(
            recaptcha_config.args[2]["config"]["site.key"],
            "site-key",
        )
        self.assertEqual(
            recaptcha_config.args[2]["config"]["secret.key"],
            "secret-key",
        )

    @patch("manager.app.clients.KeycloakClient.request")
    def test_keycloak_exempts_recovery_admin_from_onboarding_actions(
        self, request
    ) -> None:
        from manager.app.clients import KeycloakClient
        from manager.app.config import Settings

        request.return_value = [{
            "id": "admin-id",
            "username": "admin",
            "emailVerified": False,
            "requiredActions": [
                "VERIFY_EMAIL",
                "webauthn-register-passwordless",
                "CONFIGURE_RECOVERY_AUTHN_CODES",
            ],
        }]
        client = KeycloakClient(Settings.model_validate(self.environment))

        client.ensure_admin_recovery("master")

        update = request.call_args_list[-1]
        self.assertEqual(update.args[0], "PUT")
        self.assertTrue(update.args[2]["emailVerified"])
        self.assertEqual(
            update.args[2]["requiredActions"],
            ["CONFIGURE_RECOVERY_AUTHN_CODES"],
        )


if __name__ == "__main__":
    unittest.main()
