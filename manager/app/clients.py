from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .config import Settings


class UpstreamError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class InventoryClient:
    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.inventory_url.rstrip("/")

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        response = httpx.request(
            method,
            f"{self.base_url}{path}",
            json=body,
            timeout=20,
        )
        if response.status_code >= 400:
            raise UpstreamError(
                f"Inventory returned {response.status_code}: {response.text}",
                response.status_code,
            )
        return response.json() if response.content else None

    def create_realm(self, name: str, title: str, ca_cert: str, signing_key: str, verify_key: str) -> Any:
        return self.request("POST", "/realms", {
            "name": name,
            "title": title,
            "cacert": ca_cert,
            "deviceIdSigningKey": signing_key,
            "deviceIdVerificationKey": verify_key,
            "sessionTimeout": 2592000,
            "administrators": [],
            "disabled": False,
        })

    def delete_realm(self, name: str) -> Any:
        return self.request("DELETE", f"/realms/{quote(name, safe='')}")

    def create_service(self, realm: str, hub: str, payload: dict[str, Any]) -> Any:
        return self.request(
            "POST",
            f"/realms/{quote(realm, safe='')}/hubs/{quote(hub, safe='')}/services",
            payload,
        )

    def update_service(self, realm: str, hub: str, service: str, payload: dict[str, Any]) -> Any:
        return self.request(
            "PUT",
            f"/realms/{quote(realm, safe='')}/hubs/{quote(hub, safe='')}/services",
            {"name": service, **payload},
        )

    def delete_service(self, realm: str, hub: str, service: str) -> Any:
        return self.request(
            "DELETE",
            f"/realms/{quote(realm, safe='')}/hubs/{quote(hub, safe='')}/services/{quote(service, safe='')}",
        )

    def create_bff(
        self,
        realm: str,
        zone: str,
        name: str,
        hostname: str,
        upstream: str,
        oidc: tuple[str, str] | None,
        internal_issuer: str,
        certificate: str,
        certificate_key: str,
    ) -> None:
        try:
            self.request("POST", f"/realms/{quote(realm, safe='')}/zones", {
                "name": zone,
                "title": zone,
            })
        except UpstreamError as error:
            if error.status_code not in {400, 409, 422}:
                raise
        self.request(
            "POST",
            f"/realms/{quote(realm, safe='')}/zones/{quote(zone, safe='')}/subdomains",
            {"name": name, "title": name},
        )
        subdomain_urn = f"urn:chip-in:subdomain:{realm}:{zone}:{name}"
        self.request("POST", f"/realms/{quote(realm, safe='')}/virtual-hosts", {
            "name": name,
            "title": name,
            "subdomain": subdomain_urn,
            "certificate": certificate,
            "key": certificate_key,
            "disabled": False,
        })
        if oidc is None:
            action: dict[str, Any] = {"type": "proxy", "upstream": upstream}
        else:
            client_id, client_secret = oidc
            action = {
                "type": "requireAuthentication",
                "authScopeName": f"{name}-scope",
                "protectedUpstream": upstream,
                "oidcClientId": client_id,
                "oidcClientSecret": client_secret,
                "oidcRedirectUrl": f"https://{hostname}/oauth/callback",
                "oidcAuthorizationEndpoint": (
                    f"https://{hostname}/auth/realms/{realm}/protocol/openid-connect/auth"
                ),
                "oidcTokenEndpoint": (
                    f"{internal_issuer}/protocol/openid-connect/token"
                ),
            }
        routing_chain = {
            "name": f"{name}-route",
            "title": f"Routing for {hostname}",
            "rules": [
                {
                    "match": f"hostname.equals('{hostname}')",
                    "action": action,
                }
            ],
        }
        self.request("POST", f"/realms/{quote(realm, safe='')}/routing-chains", routing_chain)

    def delete_bff(self, realm: str, zone: str, name: str) -> None:
        prefix = f"/realms/{quote(realm, safe='')}"
        self.request("DELETE", f"{prefix}/routing-chains/{quote(f'{name}-route', safe='')}")
        self.request("DELETE", f"{prefix}/virtual-hosts/{quote(name, safe='')}")
        self.request(
            "DELETE",
            f"{prefix}/zones/{quote(zone, safe='')}/subdomains/{quote(name, safe='')}",
        )


class KeycloakClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = settings.keycloak_url.rstrip("/")

    def admin_token(self) -> str:
        response = httpx.post(
            f"{self.base_url}/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": self.settings.keycloak_admin_user,
                "password": self.settings.keycloak_admin_password,
            },
            timeout=20,
        )
        if response.status_code >= 400:
            raise UpstreamError(f"Keycloak authentication failed: {response.text}")
        return response.json()["access_token"]

    def request(self, method: str, path: str, body: Any = None) -> Any:
        response = httpx.request(
            method,
            f"{self.base_url}/admin{path}",
            json=body,
            headers={"Authorization": f"Bearer {self.admin_token()}"},
            timeout=20,
        )
        if response.status_code >= 400:
            raise UpstreamError(
                f"Keycloak returned {response.status_code}: {response.text}",
                response.status_code,
            )
        return response.json() if response.content else None

    def create_realm(self, name: str, title: str) -> None:
        self.request("POST", "/realms", {
            "realm": name,
            "displayName": title,
            "enabled": True,
            "registrationAllowed": False,
            "verifyEmail": True,
            "loginWithEmailAllowed": True,
            "registrationEmailAsUsername": True,
            "duplicateEmailsAllowed": False,
            "resetPasswordAllowed": False,
            "rememberMe": True,
            "internationalizationEnabled": True,
            "supportedLocales": ["ja"],
            "defaultLocale": "ja",
            "loginTheme": "ztnaas",
            "smtpServer": self.smtp_server(),
            **self.passwordless_policy(),
            "roles": {"realm": [
                {"name": "TenantOwner"},
                {"name": "TenantManager"},
                {"name": "TenantUser"},
            ]},
            "clients": [self.manager_client_representation()],
        })
        self.ensure_passwordless_browser_flow(name)
        representation = self.request("GET", f"/realms/{quote(name, safe='')}")
        representation["browserFlow"] = "ZTNaaS browser passwordless"
        self.request("PUT", f"/realms/{quote(name, safe='')}", representation)
        self.ensure_passwordless_required_action(name)

    def ensure_manager_client(self, realm: str) -> None:
        if realm == "master":
            self.ensure_admin_recovery(realm)
            self.ensure_role(realm, "TenantOwner")
            self.ensure_default_role(realm, "TenantOwner")
            self.ensure_registration_flow(realm)
            self.ensure_passwordless_browser_flow(realm)
        realm_representation = self.request(
            "GET", f"/realms/{quote(realm, safe='')}"
        )
        desired_realm = self.realm_settings(realm)
        changed = False
        for field, value in desired_realm.items():
            if field == "attributes":
                existing_attributes = realm_representation.get("attributes") or {}
                merged_attributes = {**existing_attributes, **value}
                if existing_attributes != merged_attributes:
                    realm_representation["attributes"] = merged_attributes
                    changed = True
                continue
            if realm_representation.get(field) != value:
                realm_representation[field] = value
                changed = True
        if changed:
            self.request(
                "PUT",
                f"/realms/{quote(realm, safe='')}",
                realm_representation,
            )
        clients = self.request(
            "GET",
            f"/realms/{quote(realm, safe='')}/clients"
            f"?clientId={quote(self.settings.oidc_audience, safe='')}",
        ) or []
        if not clients:
            self.request(
                "POST",
                f"/realms/{quote(realm, safe='')}/clients",
                self.manager_client_representation(),
            )
        else:
            client = clients[0]
            desired = self.manager_client_representation()
            update = False
            for field in ("redirectUris", "webOrigins"):
                if set(client.get(field, [])) != set(desired[field]):
                    client[field] = desired[field]
                    update = True
            attributes = client.setdefault("attributes", {})
            for field in (
                "pkce.code.challenge.method",
                "post.logout.redirect.uris",
            ):
                if attributes.get(field) != desired["attributes"][field]:
                    attributes[field] = desired["attributes"][field]
                    update = True
            if update:
                self.request(
                    "PUT",
                    f"/realms/{quote(realm, safe='')}/clients/{client['id']}",
                    client,
                )
        self.ensure_passwordless_required_action(realm)

    def ensure_admin_recovery(self, realm: str) -> None:
        realm_path = quote(realm, safe="")
        users = self.request(
            "GET",
            f"/realms/{realm_path}/users"
            f"?username={quote(self.settings.keycloak_admin_user, safe='')}"
            "&exact=true",
        ) or []
        if len(users) != 1:
            raise UpstreamError(
                f"Expected one Keycloak recovery admin, found {len(users)}"
            )
        admin = users[0]
        required_actions = [
            action
            for action in admin.get("requiredActions", [])
            if action
            not in {"VERIFY_EMAIL", "webauthn-register-passwordless"}
        ]
        if (
            admin.get("emailVerified")
            and admin.get("requiredActions") == required_actions
        ):
            return
        self.request(
            "PUT",
            f"/realms/{realm_path}/users/{quote(admin['id'], safe='')}",
            {
                **admin,
                "emailVerified": True,
                "requiredActions": required_actions,
            },
        )

    def realm_settings(self, realm: str) -> dict[str, Any]:
        settings: dict[str, Any] = {
            "enabled": True,
            "registrationAllowed": realm == "master",
            "verifyEmail": True,
            "loginWithEmailAllowed": True,
            "registrationEmailAsUsername": True,
            "duplicateEmailsAllowed": False,
            "resetPasswordAllowed": False,
            "rememberMe": True,
            "internationalizationEnabled": True,
            "supportedLocales": ["ja"],
            "defaultLocale": "ja",
            "loginTheme": "ztnaas",
            "smtpServer": self.smtp_server(),
            "attributes": {
                "frontendUrl": f"{self.settings.public_url}/auth",
            },
            "browserSecurityHeaders": {
                "contentSecurityPolicy": (
                    "frame-src 'self' https://www.google.com "
                    "https://www.recaptcha.net; "
                    "frame-ancestors 'self'; object-src 'none';"
                ),
                "xFrameOptions": "SAMEORIGIN",
                "xContentTypeOptions": "nosniff",
                "referrerPolicy": "no-referrer",
            },
            **self.passwordless_policy(),
        }
        if realm == "master":
            settings.update({
                "browserFlow": "ZTNaaS browser passwordless",
                "registrationFlow": "ZTNaaS tenant owner registration",
            })
        return settings

    def smtp_server(self) -> dict[str, Any]:
        sender = f"support@{self.settings.zone}"
        return {
            "host": f"email-smtp.{self.settings.aws_region}.amazonaws.com",
            "port": "587",
            "from": sender,
            "fromDisplayName": "ZTNaaS",
            "replyTo": sender,
            "replyToDisplayName": "ZTNaaS Support",
            "envelopeFrom": sender,
            "starttls": "true",
            "auth": "true",
            "user": self.settings.smtp_user_name,
            "password": self.settings.smtp_password,
        }

    def passwordless_policy(self) -> dict[str, str]:
        return {
            "webAuthnPolicyPasswordlessRpEntityName": "ZTNaaS",
            "webAuthnPolicyPasswordlessRpId": (
                f"spn-manager.master-on.{self.settings.zone}"
            ),
            "webAuthnPolicyPasswordlessRequireResidentKey": "Yes",
            "webAuthnPolicyPasswordlessUserVerificationRequirement": "required",
            "webAuthnPolicyPasswordlessAttestationConveyancePreference": "none",
        }

    def ensure_role(self, realm: str, name: str) -> None:
        realm_path = quote(realm, safe="")
        try:
            self.request("GET", f"/realms/{realm_path}/roles/{quote(name, safe='')}")
        except UpstreamError as error:
            if error.status_code != 404:
                raise
            self.request("POST", f"/realms/{realm_path}/roles", {"name": name})

    def ensure_default_role(self, realm: str, role: str) -> None:
        realm_path = quote(realm, safe="")
        default_role = f"default-roles-{realm}"
        role_payload = self.request(
            "GET", f"/realms/{realm_path}/roles/{quote(role, safe='')}"
        )
        composites = self.request(
            "GET",
            f"/realms/{realm_path}/roles/{quote(default_role, safe='')}/composites",
        ) or []
        if not any(item.get("name") == role for item in composites):
            self.request(
                "POST",
                f"/realms/{realm_path}/roles/{quote(default_role, safe='')}/composites",
                [role_payload],
            )

    def ensure_passwordless_required_action(self, realm: str) -> None:
        self.request(
            "PUT",
            f"/realms/{quote(realm, safe='')}/authentication/required-actions/"
            "webauthn-register-passwordless",
            {
                "alias": "webauthn-register-passwordless",
                "name": "WebAuthn Register Passwordless",
                "providerId": "webauthn-register-passwordless",
                "enabled": True,
                "defaultAction": True,
                "priority": 60,
                "config": {},
            },
        )

    def ensure_passwordless_browser_flow(self, realm: str) -> None:
        alias = "ZTNaaS browser passwordless"
        realm_path = quote(realm, safe="")
        flow_path = quote(alias, safe="")
        flows = self.request("GET", f"/realms/{realm_path}/authentication/flows") or []
        if not any(flow.get("alias") == alias for flow in flows):
            self.request(
                "POST",
                f"/realms/{realm_path}/authentication/flows/browser/copy",
                {"newName": alias},
            )
        executions = self.request(
            "GET",
            f"/realms/{realm_path}/authentication/flows/{flow_path}/executions",
        ) or []
        authenticator = next(
            (
                execution
                for execution in executions
                if execution.get("providerId") == "webauthn-authenticator-passwordless"
            ),
            None,
        )
        if authenticator is None:
            self.request(
                "POST",
                f"/realms/{realm_path}/authentication/flows/{flow_path}"
                "/executions/execution",
                {"provider": "webauthn-authenticator-passwordless"},
            )
            executions = self.request(
                "GET",
                f"/realms/{realm_path}/authentication/flows/{flow_path}/executions",
            ) or []
            authenticator = next(
                (
                    execution
                    for execution in executions
                    if execution.get("providerId")
                    == "webauthn-authenticator-passwordless"
                ),
                None,
            )
        if authenticator is None:
            raise UpstreamError(
                "Keycloak did not expose the passwordless WebAuthn authenticator"
            )
        if authenticator.get("requirement") != "ALTERNATIVE":
            self.request(
                "PUT",
                f"/realms/{realm_path}/authentication/flows/{flow_path}/executions",
                {**authenticator, "requirement": "ALTERNATIVE"},
            )

    def ensure_registration_flow(self, realm: str) -> None:
        alias = "ZTNaaS tenant owner registration"
        realm_path = quote(realm, safe="")
        flow_path = quote(alias, safe="")
        flows = self.request("GET", f"/realms/{realm_path}/authentication/flows") or []
        if not any(flow.get("alias") == alias for flow in flows):
            self.request(
                "POST",
                f"/realms/{realm_path}/authentication/flows/registration/copy",
                {"newName": alias},
            )
        executions = self.request(
            "GET",
            f"/realms/{realm_path}/authentication/flows/{flow_path}/executions",
        ) or []
        recaptcha = None
        for execution in executions:
            provider = execution.get("providerId") or execution.get("displayName")
            if provider == "registration-password-action":
                self.request(
                    "DELETE",
                    f"/realms/{realm_path}/authentication/executions/"
                    f"{execution['id']}",
                )
            elif provider == "registration-recaptcha-action":
                recaptcha = execution
        if recaptcha is None:
            self.request(
                "POST",
                f"/realms/{realm_path}/authentication/flows/{flow_path}"
                "/executions/execution",
                {"provider": "registration-recaptcha-action"},
            )
            executions = self.request(
                "GET",
                f"/realms/{realm_path}/authentication/flows/{flow_path}/executions",
            ) or []
            recaptcha = next(
                (
                    execution
                    for execution in executions
                    if execution.get("providerId")
                    == "registration-recaptcha-action"
                ),
                None,
            )
        if recaptcha is None:
            raise UpstreamError(
                "Keycloak registration flow does not contain the reCAPTCHA execution"
            )
        if recaptcha.get("requirement") != "REQUIRED":
            self.request(
                "PUT",
                f"/realms/{realm_path}/authentication/flows/{flow_path}/executions",
                {**recaptcha, "requirement": "REQUIRED"},
            )
        self.ensure_registration_recaptcha_config(realm, recaptcha)

    def ensure_registration_recaptcha_config(
        self,
        realm: str,
        execution: dict[str, Any],
    ) -> None:
        alias = "ZTNaaS registration reCAPTCHA"
        config = {
            "site.key": self.settings.recaptcha_site_key,
            "secret.key": self.settings.recaptcha_secret_key,
            "action": "register",
            "invisible": "false",
            "useRecaptchaNet": "false",
        }
        representation = {"alias": alias, "config": config}
        realm_path = quote(realm, safe="")
        config_id = execution.get("authenticationConfig")
        if config_id is None:
            self.request(
                "POST",
                f"/realms/{realm_path}/authentication/executions/"
                f"{execution['id']}/config",
                representation,
            )
            return
        existing = self.request(
            "GET",
            f"/realms/{realm_path}/authentication/config/{quote(config_id, safe='')}",
        ) or {}
        if (
            existing.get("alias") != alias
            or existing.get("config") != config
        ):
            self.request(
                "PUT",
                f"/realms/{realm_path}/authentication/config/"
                f"{quote(config_id, safe='')}",
                {"id": config_id, **representation},
            )

    def manager_client_representation(self) -> dict[str, Any]:
        redirect_uri = f"{self.settings.public_url}/callback"
        logout_uri = f"{self.settings.public_url}/"
        return {
            "clientId": self.settings.oidc_audience,
            "name": "ZTNaaS Manager",
            "enabled": True,
            "protocol": "openid-connect",
            "publicClient": True,
            "standardFlowEnabled": True,
            "directAccessGrantsEnabled": False,
            "redirectUris": [redirect_uri, logout_uri],
            "webOrigins": [self.settings.public_url],
            "attributes": {
                "pkce.code.challenge.method": "S256",
                "post.logout.redirect.uris": logout_uri,
            },
            "protocolMappers": [
                {
                    "name": "ztnaas-manager-audience",
                    "protocol": "openid-connect",
                    "protocolMapper": "oidc-audience-mapper",
                    "consentRequired": False,
                    "config": {
                        "included.client.audience": self.settings.oidc_audience,
                        "id.token.claim": "false",
                        "access.token.claim": "true",
                    },
                }
            ],
        }

    def delete_realm(self, name: str) -> None:
        self.request("DELETE", f"/realms/{quote(name, safe='')}")

    def list_users(self, realm: str) -> list[dict[str, Any]]:
        return self.request("GET", f"/realms/{quote(realm, safe='')}/users") or []

    def create_user(
        self,
        realm: str,
        email: str,
        first_name: str,
        last_name: str,
        role: str,
        redirect_uri: str,
    ) -> None:
        realm_path = quote(realm, safe="")
        response = httpx.post(
            f"{self.base_url}/admin/realms/{realm_path}/users",
            json={
                "username": email,
                "email": email,
                "firstName": first_name,
                "lastName": last_name,
                "enabled": True,
                "emailVerified": False,
                "requiredActions": ["VERIFY_EMAIL", "webauthn-register-passwordless"],
            },
            headers={"Authorization": f"Bearer {self.admin_token()}"},
            timeout=20,
        )
        if response.status_code >= 400 or not response.headers.get("Location"):
            raise UpstreamError(f"Unable to create Keycloak user: {response.text}")
        user_id = response.headers["Location"].rstrip("/").rsplit("/", 1)[-1]
        role_payload = self.request(
            "GET", f"/realms/{realm_path}/roles/{quote(role, safe='')}"
        )
        self.request(
            "POST",
            f"/realms/{realm_path}/users/{user_id}/role-mappings/realm",
            [role_payload],
        )
        self.request(
            "PUT",
            f"/realms/{realm_path}/users/{user_id}/execute-actions-email"
            f"?redirect_uri={quote(redirect_uri, safe='')}"
            f"&client_id={quote(self.settings.oidc_audience, safe='')}",
            ["VERIFY_EMAIL", "webauthn-register-passwordless"],
        )

    def update_user(self, realm: str, user_id: str, enabled: bool) -> None:
        self.request(
            "PUT",
            f"/realms/{quote(realm, safe='')}/users/{quote(user_id, safe='')}",
            {"enabled": enabled},
        )

    def delete_user(self, realm: str, user_id: str) -> None:
        self.request(
            "DELETE",
            f"/realms/{quote(realm, safe='')}/users/{quote(user_id, safe='')}",
        )

    def delete_bff_client(self, realm: str, name: str) -> None:
        client_id = f"ztnaas-bff-{name}"
        clients = self.request(
            "GET",
            f"/realms/{quote(realm, safe='')}/clients?clientId={quote(client_id, safe='')}",
        ) or []
        for client in clients:
            self.request(
                "DELETE",
                f"/realms/{quote(realm, safe='')}/clients/{client['id']}",
            )

    def create_bff_client(self, realm: str, name: str, redirect_uri: str) -> tuple[str, str]:
        client_id = f"ztnaas-bff-{name}"
        self.request("POST", f"/realms/{quote(realm, safe='')}/clients", {
            "clientId": client_id,
            "name": name,
            "enabled": True,
            "protocol": "openid-connect",
            "publicClient": False,
            "standardFlowEnabled": True,
            "redirectUris": [redirect_uri],
            "webOrigins": [redirect_uri.rsplit("/", 1)[0]],
        })
        clients = self.request(
            "GET",
            f"/realms/{quote(realm, safe='')}/clients?clientId={quote(client_id, safe='')}",
        ) or []
        if len(clients) != 1:
            raise UpstreamError("Unable to retrieve Keycloak BFF client")
        if not clients[0].get("secret"):
            secret = self.request(
                "POST",
                f"/realms/{quote(realm, safe='')}/clients/{clients[0]['id']}"
                "/client-secret",
            )
            if not isinstance(secret, dict) or not secret.get("value"):
                raise UpstreamError("Unable to retrieve Keycloak BFF client secret")
            return client_id, str(secret["value"])
        return client_id, clients[0]["secret"]


class CloudflareClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.headers = {
            "Authorization": f"Bearer {settings.cloudflare_api_token}",
            "Content-Type": "application/json",
        }

    def create_cname(self, hostname: str, target: str) -> str:
        response = httpx.post(
            "https://api.cloudflare.com/client/v4/zones/"
            f"{self.settings.cloudflare_zone_id}/dns_records",
            headers=self.headers,
            json={
                "type": "CNAME",
                "name": hostname,
                "content": target,
                "ttl": 1,
                "proxied": True,
            },
            timeout=20,
        )
        body = response.json()
        if response.status_code >= 400 or not body.get("success"):
            raise UpstreamError(f"Cloudflare DNS create failed: {response.text}")
        return str(body["result"]["id"])

    def delete_records(self, hostname: str) -> None:
        response = httpx.get(
            "https://api.cloudflare.com/client/v4/zones/"
            f"{self.settings.cloudflare_zone_id}/dns_records",
            headers=self.headers,
            params={"type": "CNAME", "name": hostname},
            timeout=20,
        )
        body = response.json()
        if response.status_code >= 400 or not body.get("success"):
            raise UpstreamError(f"Cloudflare DNS lookup failed: {response.text}")
        for record in body.get("result", []):
            httpx.delete(
                "https://api.cloudflare.com/client/v4/zones/"
                f"{self.settings.cloudflare_zone_id}/dns_records/{record['id']}",
                headers=self.headers,
                timeout=20,
            ).raise_for_status()


class StepCaClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def root_fingerprint(self) -> str:
        return self.settings.step_ca_fingerprint

    def realm_ca_certificate(self) -> str:
        response = httpx.get(f"{self.settings.step_ca_url}/roots.pem", timeout=20)
        if response.status_code >= 400:
            raise UpstreamError(f"Unable to fetch step-ca roots: {response.text}")
        return response.text

    def issue_jwt(self, common_name: str) -> str:
        password_path = Path(self.settings.jwk_provisioner_password)
        if not password_path.is_file():
            raise UpstreamError("JWK provisioner password Secret is not mounted")
        response = httpx.get(
            f"{self.settings.step_ca_url}/provisioners/"
            f"{self.settings.jwk_kid}/encrypted-key",
            timeout=20,
        )
        if response.status_code >= 400:
            raise UpstreamError(
                f"Unable to fetch JWK provisioner key: {response.text}"
            )
        encrypted_key = response.json().get("key")
        if not isinstance(encrypted_key, str) or not encrypted_key.strip():
            raise UpstreamError("step-ca returned an invalid JWK provisioner key")
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as key_file:
            key_file.write(encrypted_key)
            key_file.flush()
            Path(key_file.name).chmod(0o600)
            result = subprocess.run(
                [
                    "step", "crypto", "jwt", "sign",
                    "--key", key_file.name,
                    "--password-file", str(password_path),
                    "--iss", "cert-manager",
                    "--sub", common_name,
                    "--aud", "https://localhost/1.0/sign",
                    "--exp", str(int(__import__("time").time()) + 300),
                ],
                input=json.dumps({"sans": [common_name]}),
                text=True,
                capture_output=True,
                check=False,
            )
        if result.returncode:
            raise UpstreamError("Unable to sign step-ca certificate token")
        return result.stdout.strip()
