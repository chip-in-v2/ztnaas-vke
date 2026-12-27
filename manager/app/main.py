from __future__ import annotations

import hashlib
from typing import Annotated, Any
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .auth import current_user, require_manager_role, require_tenant_access, user_subject
from .clients import CloudflareClient, InventoryClient, KeycloakClient, StepCaClient, UpstreamError
from .config import Settings, get_settings
from .database import Bff, Consumer, EndpointStatus, Provider, Service, Tenant, get_session, initialize_database
from .kubernetes import KubernetesClient
from .schemas import (
    BffCreate,
    BffResponse,
    CertificateTokenResponse,
    EndpointCreate,
    EndpointResponse,
    ServiceCreate,
    ServiceResponse,
    ServiceUpdate,
    TenantCreate,
    TenantResponse,
    UserInvite,
    UserStateUpdate,
)


app = FastAPI(
    title="ZTNaaS Manager API",
    version="1.0.0",
    description="REST API and web dashboard for the ZTNaaS SPN management system.",
)
Database = Annotated[Session, Depends(get_session)]
User = Annotated[dict[str, Any], Depends(current_user)]
SettingsDependency = Annotated[Settings, Depends(get_settings)]
static_directory = Path(__file__).parent / "static"
if (static_directory / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=static_directory / "assets"), name="assets")


@app.on_event("startup")
def startup() -> None:
    initialize_database()


@app.get("/healthz")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/config")
def public_config(settings: SettingsDependency) -> dict[str, str]:
    KeycloakClient(settings).ensure_manager_client("master")
    return {
        "keycloak_url": "/auth",
        "client_id": settings.oidc_audience,
        "master_realm": "master",
        "redirect_uri": f"{settings.public_url}/callback",
    }


@app.get("/api/v1/me")
def current_profile(user: User) -> dict[str, Any]:
    email = user.get("email")
    gravatar_url = None
    if email:
        normalized_email = str(email).strip().lower()
        email_hash = hashlib.sha256(normalized_email.encode("utf-8")).hexdigest()
        gravatar_url = f"https://www.gravatar.com/avatar/{email_hash}?s=64&d=404"
    return {
        "subject": user_subject(user),
        "name": user.get("name") or user.get("preferred_username") or user_subject(user),
        "email": email,
        "gravatar_url": gravatar_url,
        "roles": user.get("realm_access", {}).get("roles", []),
        "realm": token_realm(user),
    }


def token_realm(user: dict[str, Any]) -> str:
    issuer = str(user.get("iss", "")).rstrip("/")
    marker = "/realms/"
    if marker not in issuer:
        raise HTTPException(status_code=401, detail="Token realm is missing")
    return issuer.rsplit(marker, 1)[1]


@app.delete("/api/v1/profile", status_code=204)
def delete_orphan_profile(
    user: User,
    settings: SettingsDependency,
) -> Response:
    KeycloakClient(settings).delete_user(token_realm(user), user_subject(user))
    return Response(status_code=204)


def find_tenant(session: Session, name: str) -> Tenant:
    tenant = session.get(Tenant, name)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


def find_service(session: Session, tenant_name: str, service_id: int) -> Service:
    service = session.get(Service, service_id)
    if service is None or service.tenant_name != tenant_name:
        raise HTTPException(status_code=404, detail="Service not found")
    return service


def device_keys() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return private_pem, public_pem


def inventory_payload(service: Service) -> dict[str, Any]:
    active_provider = next(
        (endpoint for endpoint in service.providers if endpoint.status == EndpointStatus.active),
        None,
    )
    return {
        "name": service.name,
        "title": service.title,
        "description": service.description,
        "provider": active_provider.common_name if active_provider else "unregistered",
        "consumers": [
            endpoint.common_name
            for endpoint in service.consumers
            if endpoint.status == EndpointStatus.active
        ],
    }


@app.get("/api/v1/tenants", response_model=list[TenantResponse])
def list_tenants(session: Database, user: User) -> list[Tenant]:
    statement = select(Tenant)
    realm = token_realm(user)
    if realm != "master":
        statement = statement.where(Tenant.keycloak_realm == realm)
    else:
        statement = statement.where(Tenant.owner_subject == user_subject(user))
    return list(session.scalars(statement))


@app.post("/api/v1/tenants", response_model=TenantResponse, status_code=201)
def create_tenant(
    payload: TenantCreate,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Tenant:
    keycloak = KeycloakClient(settings)
    inventory = InventoryClient(settings)
    step_ca = StepCaClient(settings)
    signing_key, verification_key = device_keys()
    keycloak.create_realm(payload.name, payload.title)
    try:
        inventory.create_realm(
            payload.name,
            payload.title,
            step_ca.realm_ca_certificate(),
            signing_key,
            verification_key,
        )
        tenant = Tenant(
            name=payload.name,
            title=payload.title,
            owner_subject=user_subject(user),
            keycloak_realm=payload.name,
        )
        session.add(tenant)
        session.commit()
        session.refresh(tenant)
        return tenant
    except (UpstreamError, IntegrityError):
        session.rollback()
        keycloak.delete_realm(payload.name)
        raise


@app.delete("/api/v1/tenants/{tenant_name}", status_code=204)
def delete_tenant(
    tenant_name: str,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Response:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    InventoryClient(settings).delete_realm(tenant_name)
    KeycloakClient(settings).delete_realm(tenant_name)
    session.delete(tenant)
    session.commit()
    return Response(status_code=204)


@app.get("/api/v1/tenants/{tenant_name}/services", response_model=list[ServiceResponse])
def list_services(tenant_name: str, session: Database, user: User) -> list[Service]:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    return list(session.scalars(select(Service).where(Service.tenant_name == tenant_name)))


@app.post("/api/v1/tenants/{tenant_name}/services", response_model=ServiceResponse, status_code=201)
def create_service(
    tenant_name: str,
    payload: ServiceCreate,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Service:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    service = Service(tenant_name=tenant_name, **payload.model_dump())
    session.add(service)
    try:
        session.flush()
        InventoryClient(settings).create_service(
            tenant_name,
            service.hub,
            inventory_payload(service),
        )
        session.commit()
        session.refresh(service)
        return service
    except (UpstreamError, IntegrityError):
        session.rollback()
        raise


@app.put("/api/v1/tenants/{tenant_name}/services/{service_id}", response_model=ServiceResponse)
def update_service(
    tenant_name: str,
    service_id: int,
    payload: ServiceUpdate,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Service:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    service = find_service(session, tenant_name, service_id)
    service.title = payload.title
    service.description = payload.description
    session.flush()
    InventoryClient(settings).update_service(
        tenant_name,
        service.hub,
        service.name,
        inventory_payload(service),
    )
    session.commit()
    session.refresh(service)
    return service


@app.delete("/api/v1/tenants/{tenant_name}/services/{service_id}", status_code=204)
def delete_service(
    tenant_name: str,
    service_id: int,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Response:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    service = find_service(session, tenant_name, service_id)
    InventoryClient(settings).delete_service(tenant_name, service.hub, service.name)
    session.delete(service)
    session.commit()
    return Response(status_code=204)


def endpoint_collection(service: Service, endpoint_type: str) -> list:
    return service.providers if endpoint_type == "providers" else service.consumers


@app.get("/api/v1/tenants/{tenant_name}/services/{service_id}/{endpoint_type}", response_model=list[EndpointResponse])
def list_endpoints(
    tenant_name: str,
    service_id: int,
    endpoint_type: str,
    session: Database,
    user: User,
) -> list:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    service = find_service(session, tenant_name, service_id)
    if endpoint_type not in {"providers", "consumers"}:
        raise HTTPException(status_code=404, detail="Endpoint type not found")
    return endpoint_collection(service, endpoint_type)


@app.post("/api/v1/tenants/{tenant_name}/services/{service_id}/{endpoint_type}", response_model=CertificateTokenResponse, status_code=201)
def register_endpoint(
    tenant_name: str,
    service_id: int,
    endpoint_type: str,
    payload: EndpointCreate,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> CertificateTokenResponse:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    service = find_service(session, tenant_name, service_id)
    if endpoint_type not in {"providers", "consumers"}:
        raise HTTPException(status_code=404, detail="Endpoint type not found")
    step_ca = StepCaClient(settings)
    token = CertificateTokenResponse(
        token=step_ca.issue_jwt(payload.common_name),
        ca_url=settings.step_ca_url,
        root_ca_fingerprint=step_ca.root_fingerprint(),
    )
    model = Provider if endpoint_type == "providers" else Consumer
    endpoint = model(service_id=service.id, **payload.model_dump())
    session.add(endpoint)
    session.flush()
    InventoryClient(settings).update_service(
        tenant_name,
        service.hub,
        service.name,
        inventory_payload(service),
    )
    session.commit()
    return token


@app.delete("/api/v1/tenants/{tenant_name}/services/{service_id}/{endpoint_type}/{endpoint_id}", status_code=204)
def revoke_endpoint(
    tenant_name: str,
    service_id: int,
    endpoint_type: str,
    endpoint_id: int,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Response:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    service = find_service(session, tenant_name, service_id)
    if endpoint_type == "providers":
        endpoint = session.get(Provider, endpoint_id)
    elif endpoint_type == "consumers":
        endpoint = session.get(Consumer, endpoint_id)
    else:
        raise HTTPException(status_code=404, detail="Endpoint type not found")
    if endpoint is None or endpoint.service_id != service.id:
        raise HTTPException(status_code=404, detail="Endpoint not found")
    endpoint.status = EndpointStatus.revoked
    session.flush()
    InventoryClient(settings).update_service(
        tenant_name,
        service.hub,
        service.name,
        inventory_payload(service),
    )
    session.commit()
    return Response(status_code=204)


@app.get("/api/v1/tenants/{tenant_name}/users")
def list_users(
    tenant_name: str,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> list[dict[str, Any]]:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    return KeycloakClient(settings).list_users(tenant_name)


@app.post("/api/v1/tenants/{tenant_name}/users/invite", status_code=202)
def invite_user(
    tenant_name: str,
    payload: UserInvite,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> dict[str, str]:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    owner_from_master = (
        token_realm(user) == "master"
        and user_subject(user) == tenant.owner_subject
    )
    if (
        not owner_from_master
        and "TenantOwner" not in user.get("realm_access", {}).get("roles", [])
    ):
        raise HTTPException(status_code=403, detail="Only tenant owners can invite users")
    KeycloakClient(settings).create_user(
        tenant_name,
        payload.email,
        payload.first_name,
        payload.last_name,
        payload.role,
        payload.redirect_uri,
    )
    return {"status": "invitation-sent"}


@app.patch("/api/v1/tenants/{tenant_name}/users/{user_id}")
def set_user_enabled(
    tenant_name: str,
    user_id: str,
    payload: UserStateUpdate,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> dict[str, bool]:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    KeycloakClient(settings).update_user(tenant_name, user_id, payload.enabled)
    return {"enabled": payload.enabled}


@app.delete("/api/v1/tenants/{tenant_name}/users/me", status_code=204)
def delete_current_user(
    tenant_name: str,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Response:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    KeycloakClient(settings).delete_user(tenant_name, user_subject(user))
    return Response(status_code=204)


@app.delete("/api/v1/tenants/{tenant_name}/users/{user_id}", status_code=204)
def delete_user(
    tenant_name: str,
    user_id: str,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Response:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    KeycloakClient(settings).delete_user(tenant_name, user_id)
    return Response(status_code=204)


@app.get("/api/v1/tenants/{tenant_name}/bffs", response_model=list[BffResponse])
def list_bffs(tenant_name: str, session: Database, user: User) -> list[Bff]:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    return list(session.scalars(select(Bff).where(Bff.tenant_name == tenant_name)))


@app.post("/api/v1/tenants/{tenant_name}/bffs", response_model=BffResponse, status_code=201)
def create_bff(
    tenant_name: str,
    payload: BffCreate,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Bff:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    service = find_service(session, tenant_name, payload.service_id)
    zone = f"{tenant_name}-on.{settings.zone}"
    hostname = f"{payload.name}.{zone}"
    CloudflareClient(settings).create_cname(
        hostname, f"spn-manager.master-on.{settings.zone}"
    )
    oidc = KeycloakClient(settings).create_bff_client(
        tenant_name, payload.name, f"https://{hostname}/oauth/callback"
    ) if payload.use_keycloak else None
    upstream, certificate, certificate_key = KubernetesClient(
        settings
    ).create_bff_consumer(payload.name, payload.common_name, hostname)
    consumer = Consumer(
        service_id=service.id,
        name=f"bff-{payload.name}",
        common_name=payload.common_name,
    )
    session.add(consumer)
    session.flush()
    InventoryClient(settings).update_service(
        tenant_name, service.hub, service.name, inventory_payload(service)
    )
    InventoryClient(settings).create_bff(
        tenant_name,
        zone,
        payload.name,
        hostname,
        upstream,
        oidc,
        f"{settings.keycloak_url}/realms/{tenant_name}",
        certificate,
        certificate_key,
    )
    bff = Bff(
        tenant_name=tenant_name,
        name=payload.name,
        service_id=service.id,
        hostname=hostname,
        upstream=upstream,
        keycloak_client_id=oidc[0] if oidc else f"public-{payload.name}",
    )
    session.add(bff)
    session.commit()
    session.refresh(bff)
    return bff


@app.put("/api/v1/tenants/{tenant_name}/bffs/{bff_id}", response_model=BffResponse)
def update_bff(
    tenant_name: str,
    bff_id: int,
    payload: BffCreate,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Bff:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    bff = session.get(Bff, bff_id)
    if bff is None or bff.tenant_name != tenant_name:
        raise HTTPException(status_code=404, detail="BFF not found")
    service = find_service(session, tenant_name, payload.service_id)
    previous_service = find_service(session, tenant_name, bff.service_id)
    if payload.name != bff.name:
        raise HTTPException(status_code=422, detail="BFF name cannot be changed")
    oidc = KeycloakClient(settings).create_bff_client(
        tenant_name, bff.name, f"https://{bff.hostname}/oauth/callback"
    ) if payload.use_keycloak else None
    upstream, certificate, certificate_key = KubernetesClient(
        settings
    ).create_bff_consumer(bff.name, payload.common_name, bff.hostname)
    bff.service_id = service.id
    bff.upstream = upstream
    bff.keycloak_client_id = oidc[0] if oidc else f"public-{bff.name}"
    moving_consumer = next(
        (
            consumer
            for consumer in previous_service.consumers
            if consumer.name == f"bff-{bff.name}"
        ),
        None,
    )
    for consumer in previous_service.consumers:
        if consumer.name == f"bff-{bff.name}":
            consumer.service_id = service.id
            consumer.common_name = payload.common_name
            break
    if previous_service.id != service.id:
        old_payload = inventory_payload(previous_service)
        if moving_consumer:
            old_payload["consumers"] = [
                consumer.common_name
                for consumer in previous_service.consumers
                if consumer is not moving_consumer
                and consumer.status == EndpointStatus.active
            ]
        InventoryClient(settings).update_service(
            tenant_name,
            previous_service.hub,
            previous_service.name,
            old_payload,
        )
    new_payload = inventory_payload(service)
    if previous_service.id != service.id and moving_consumer:
        if moving_consumer.common_name not in new_payload["consumers"]:
            new_payload["consumers"].append(moving_consumer.common_name)
    InventoryClient(settings).update_service(
        tenant_name, service.hub, service.name, new_payload
    )
    InventoryClient(settings).delete_bff(
        tenant_name, f"{tenant_name}-on.{settings.zone}", bff.name
    )
    InventoryClient(settings).create_bff(
        tenant_name,
        f"{tenant_name}-on.{settings.zone}",
        bff.name,
        bff.hostname,
        upstream,
        oidc,
        f"{settings.keycloak_url}/realms/{tenant_name}",
        certificate,
        certificate_key,
    )
    session.commit()
    session.refresh(bff)
    return bff


@app.delete("/api/v1/tenants/{tenant_name}/bffs/{bff_id}", status_code=204)
def delete_bff(
    tenant_name: str,
    bff_id: int,
    session: Database,
    user: User,
    settings: SettingsDependency,
) -> Response:
    tenant = find_tenant(session, tenant_name)
    require_tenant_access(user, tenant)
    require_manager_role(user, tenant)
    bff = session.get(Bff, bff_id)
    if bff is None or bff.tenant_name != tenant_name:
        raise HTTPException(status_code=404, detail="BFF not found")
    InventoryClient(settings).delete_bff(
        tenant_name,
        f"{tenant_name}-on.{settings.zone}",
        bff.name,
    )
    KeycloakClient(settings).delete_bff_client(tenant_name, bff.name)
    KubernetesClient(settings).delete_bff_consumer(bff.name)
    CloudflareClient(settings).delete_records(bff.hostname)
    service = find_service(session, tenant_name, bff.service_id)
    consumers_after_delete = list(service.consumers)
    for consumer in consumers_after_delete:
        if consumer.name == f"bff-{bff.name}":
            session.delete(consumer)
    session.flush()
    inventory = inventory_payload(service)
    inventory["consumers"] = [
        consumer.common_name
        for consumer in consumers_after_delete
        if consumer.name != f"bff-{bff.name}"
        and consumer.status == EndpointStatus.active
    ]
    InventoryClient(settings).update_service(
        tenant_name,
        service.hub,
        service.name,
        inventory,
    )
    session.delete(bff)
    session.commit()
    return Response(status_code=204)


@app.get("/{path:path}", include_in_schema=False)
def dashboard(path: str) -> Response:
    index = static_directory / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404, detail="Dashboard assets are not installed")
    return FileResponse(index)
