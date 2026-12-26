from functools import lru_cache
from typing import Annotated, Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import jwt

from .config import Settings, get_settings


bearer = HTTPBearer(auto_error=False)


@lru_cache
def issuer_keys(jwks_url: str) -> dict[str, Any]:
    response = httpx.get(
        jwks_url,
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Bearer token is required")
    try:
        issuer = jwt.get_unverified_claims(credentials.credentials).get("iss")
        if not isinstance(issuer, str):
            raise ValueError("Token issuer is missing")
        expected_prefix = settings.oidc_issuer.rsplit("/realms/", 1)
        internal_prefix = settings.oidc_jwks_url.rsplit("/realms/", 1)
        if len(expected_prefix) != 2 or len(internal_prefix) != 2:
            raise ValueError("OIDC issuer configuration is invalid")
        issuer_parts = urlsplit(issuer)
        expected_parts = urlsplit(expected_prefix[0])
        realm_path = issuer_parts.path.removesuffix("/").rsplit("/realms/", 1)
        if (
            len(realm_path) != 2
            or (issuer_parts.scheme, issuer_parts.netloc)
            != (expected_parts.scheme, expected_parts.netloc)
            or urlunsplit((issuer_parts.scheme, issuer_parts.netloc, realm_path[0], "", ""))
            != expected_prefix[0]
            or not realm_path[1].replace("-", "").isalnum()
        ):
            raise ValueError("Token issuer is not managed by this installation")
        realm = realm_path[1]
        jwks_url = (
            f"{internal_prefix[0]}/realms/{realm}/protocol/openid-connect/certs"
        )
        return jwt.decode(
            credentials.credentials,
            issuer_keys(jwks_url),
            audience=settings.oidc_audience,
            issuer=issuer,
            options={"verify_at_hash": False},
        )
    except Exception as error:
        raise HTTPException(status_code=401, detail="Invalid access token") from error


def user_subject(user: dict[str, Any]) -> str:
    subject = user.get("sub")
    if not isinstance(subject, str) or not subject:
        raise HTTPException(status_code=401, detail="Token subject is missing")
    return subject


def require_role(user: dict[str, Any], roles: set[str]) -> None:
    realm_roles = user.get("realm_access", {}).get("roles", [])
    if roles.isdisjoint(realm_roles):
        raise HTTPException(status_code=403, detail="Insufficient role")


def require_tenant_access(user: dict[str, Any], tenant: Any) -> None:
    issuer = str(user.get("iss", "")).rstrip("/")
    marker = "/realms/"
    realm = issuer.rsplit(marker, 1)[1] if marker in issuer else ""
    if realm == "master":
        if user.get("sub") == tenant.owner_subject:
            return
        allowed = False
    else:
        require_role(user, {"TenantOwner", "TenantManager", "TenantUser"})
        allowed = realm == tenant.keycloak_realm
    if not allowed:
        raise HTTPException(status_code=403, detail="Tenant access denied")


def require_manager_role(user: dict[str, Any], tenant: Any | None = None) -> None:
    issuer = str(user.get("iss", "")).rstrip("/")
    marker = "/realms/"
    realm = issuer.rsplit(marker, 1)[1] if marker in issuer else ""
    if (
        tenant is not None
        and realm == "master"
        and user.get("sub") == tenant.owner_subject
    ):
        return
    require_role(user, {"TenantOwner", "TenantManager"})
