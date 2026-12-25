from functools import lru_cache
from typing import Annotated, Any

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
        return jwt.decode(
            credentials.credentials,
            issuer_keys(settings.oidc_jwks_url),
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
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
    require_role(user, {"TenantOwner", "TenantManager", "TenantUser"})
    if user.get("sub") != tenant.owner_subject and "TenantOwner" not in user.get("realm_access", {}).get("roles", []):
        raise HTTPException(status_code=403, detail="Tenant access denied")


def require_manager_role(user: dict[str, Any]) -> None:
    require_role(user, {"TenantOwner", "TenantManager"})
