# WIP: ZTNaaS implementation handoff

Last updated: 2026-12-25

## Scope and current decisions

The implementation target is the README section from `認証` onward, plus the SPN core required to make those flows operational.

Confirmed decisions:

- Manager is implemented in this repository as FastAPI + PostgreSQL.
- Keycloak is a single shared deployment, with one Keycloak realm per tenant.
- Provider/consumer metadata is stored in the Manager PostgreSQL database. Inventory remains the SPN runtime source of truth and receives only provider/consumer CN strings through the existing Service model.
- Manager API returns the one-time step-ca certificate token for provider/consumer enrollment.
- Current delivery scope is Backend + Kubernetes + REST API + React dashboard.
- Staging server certificates: step-ca JWK `StepIssuer`.
- Production server certificates: Let's Encrypt `ztnaas-issuer` ACME `ClusterIssuer`.
- Client/SPN agent certificates in all stages: step-ca JWK `StepIssuer`.
- BFF server certificates follow the stage-specific server policy.
- JWK encrypted private key is fetched at runtime from:
  `GET {STEP_CA_URL}/provisioners/{JWK_KID}/encrypted-key` (`.key`).
  It is not stored in Codespaces Secrets or Kubernetes Secrets.

## Implemented files

### Argo CD applications

- `argocd/apps/spn.yaml`: deploys `k8s/spn` into `spn`.
- `argocd/apps/step-issuer.yaml`: installs `smallstep/step-issuer` 1.12.1.
- `argocd/apps/keycloak.yaml`: Keycloak 25.2.0 + bundled PostgreSQL.
- `argocd/apps/manager-db.yaml`: Manager PostgreSQL 18.12.34.
- `argocd/apps/manager.yaml`: deploys `k8s/manager` into `spn`.
- `argocd/bootstrap/project.yaml`: allows Bitnami and Smallstep chart repositories.

### SPN core

- `k8s/spn/inventory.yaml`
  - StatefulSet with embedded etcd sidecar and chip-in inventory.
  - 10Gi PVC.
  - Reads runtime-generated `spn-inventory-config` Secret.
  - Readiness/liveness use `GET /v1/realms`.
- `k8s/spn/hub.yaml`
  - SPN Hub Deployment.
  - UDP NodePort 4433.
- `k8s/spn/gateway.yaml`
  - SPN Gateway + Redis.
  - Public HTTP/HTTPS NodePorts 80/443.
  - SPN Gateway listens on 7080/7443 and terminates inventory-provided TLS certificates.

### Manager backend

- `manager/app/main.py`: FastAPI routes and orchestration.
- `manager/app/database.py`: SQLAlchemy models for Tenant, Service, Provider, Consumer, BFF.
- `manager/app/clients.py`: Inventory, Keycloak, Cloudflare, and step-ca clients.
- `manager/app/kubernetes.py`: dynamic BFF consumer Deployment/Service and cert-manager Certificates.
- `manager/app/auth.py`: OIDC bearer token verification and role checks.
- `manager/app/config.py`: environment configuration.
- `manager/app/schemas.py`: request/response schemas.
- `manager/Dockerfile`: includes Smallstep CLI.
- `.github/workflows/manager-image.yml`: publishes GHCR `ztnaas-vke-manager:main`.
- `k8s/manager/resources.yaml`: ServiceAccount, least-privilege Role, Deployment, Service.

### Manager dashboard

- `manager/web/`: React + TypeScript + Vite dashboard using Tailwind CSS and Radix/shadcn-style UI primitives.
- OAuth 2.0 Authorization Code + PKCE login for the `master` or a tenant realm.
- Collapsible sidebar, tenant/service/BFF/user screens, Provider/Consumer enrollment, one-time certificate-token display, profile and logout menu.
- The dashboard is built in the Manager multi-stage Docker image and served by FastAPI.
- npm dependencies are exact-pinned and lifecycle install scripts are disabled.

### Bootstrap and infrastructure

- `scripts/install-infra-apps.py`
  - Creates Keycloak, Manager DB, JWK password, Manager API, and Cloudflare Secrets.
  - Installs/waits for step-issuer.
  - Creates namespaced `StepIssuer` in `spn` for every stage.
  - Creates staging Manager server cert from step-ca; production from Let's Encrypt.
  - Creates SPN Hub server cert from step-ca in every stage.
  - Generates/preserves the master realm inventory config.
  - Fetches step-ca root PEM and injects the Manager/Hub TLS secrets into Inventory config.
- `terraform/dns.tf`: direct, non-proxied SPN Hub UDP A records for every node at `spn-hub.${ZONE}`.
- `scripts/issue-spn-client-certificate.py`: operator CLI for standalone client Certificate issuance.
- `README.md`, `INFRA.md`, and `API.md`: updated for the implemented API/dashboard scope.

## Implemented API surface

- `GET /healthz`
- `DELETE /api/v1/profile`
- `GET|POST /api/v1/tenants`
- `DELETE /api/v1/tenants/{tenant_name}`
- `GET|POST /api/v1/tenants/{tenant_name}/services`
- `PUT|DELETE /api/v1/tenants/{tenant_name}/services/{service_id}`
- `GET|POST /api/v1/tenants/{tenant_name}/services/{service_id}/{endpoint_type}`
  - `endpoint_type`: `providers` or `consumers`
- `DELETE /api/v1/tenants/{tenant_name}/services/{service_id}/{endpoint_type}/{endpoint_id}`
- `GET /api/v1/tenants/{tenant_name}/users`
- `POST /api/v1/tenants/{tenant_name}/users/invite`
- `PATCH /api/v1/tenants/{tenant_name}/users/{user_id}`
- `DELETE /api/v1/tenants/{tenant_name}/users/me`
- `DELETE /api/v1/tenants/{tenant_name}/users/{user_id}`
- `GET|POST /api/v1/tenants/{tenant_name}/bffs`
- `PUT|DELETE /api/v1/tenants/{tenant_name}/bffs/{bff_id}`
- `GET /api/v1/config`, `GET /api/v1/me`
- FastAPI OpenAPI: `/openapi.json`, `/docs`, `/redoc`
- API specification: `API.md`

## SPN and documentation analysis

### Inventory

- Inventory is the authoritative runtime configuration repository for SPN Hub and SPN Gateway.
- It stores realms, zones, subdomains, virtual hosts, routing chains, hubs, and services in etcd.
- Its API prefix is `/v1`.
- Required realm fields include:
  - `cacert`
  - `deviceIdSigningKey`
  - `deviceIdVerificationKey`
  - `sessionTimeout`
  - `administrators`
  - `disabled`
- A Hub requires `fqdn`, `serverAddress`, `serverPort`, `serverCert`, and `serverCertKey`.
- A Service maps a provider CN plus a list of consumer CNs.
- The current upstream Inventory model does not contain separate Provider/Consumer entities; Manager PostgreSQL stores their lifecycle metadata and syncs only active CN values into Inventory.

### SPN Hub

- `spnhub` reads `SPNHUB_INVENTORY_URL` and loads one or more Hub definitions from Inventory.
- Public listener is UDP/4433 (QUIC).
- SPN Agent provider/consumer authentication is mTLS-style client certificate identity using the realm CA and Hub server certificate.
- Current deployment uses `spn-hub.${ZONE}` rather than lab hardcoded IP/hostname values.
- Terraform firewall already contains a public UDP/4433 rule.
- `spn-hub` has a fixed UDP NodePort 4433.

### SPN Gateway

- `spngw` reads `APIGW_INVENTORY_URL`, uses Redis, and requires at least one TLS VirtualHost certificate before it starts.
- It serves HTTP 7080 and HTTPS 7443 internally.
- Kubernetes exposes them as NodePorts 80 and 443 because k3s ServiceLB is disabled.
- Inventory routing sends `/auth` on the Manager hostname to Keycloak and all remaining Manager traffic to Manager API.
- BFF-specific VirtualHost/RoutingChain entries are added dynamically by Manager API.

### Keycloak

- Single shared Keycloak deployment in `identity`.
- Served at `/auth` behind the SPN Gateway.
- A tenant creation call creates a same-named Keycloak realm.
- Realm roles: `TenantOwner`, `TenantManager`, `TenantUser`.
- User invitation uses Keycloak required actions: email verification and WebAuthn registration; passwords are not created.

### Certificate and identity flow

- Staging Manager/BFF server certs use `StepIssuer` (`certmanager.step.sm`).
- Production Manager/BFF server certs use `ClusterIssuer/ztnaas-issuer` (Let's Encrypt).
- SPN Hub and all client certs use step-ca `StepIssuer` in every stage.
- Client registration returns:
  - 5-minute JWK JWT,
  - step-ca URL,
  - configured root fingerprint.
- Manager fetches the JWK encrypted private key from step-ca for every issuance request and uses a temporary mode-0600 file for `step crypto jwt sign`.
- Existing `scripts/issue-spn-client-certificate.py` delegates to cert-manager instead of locally signing the token; it is intended for cluster-hosted client Certificates.

## Validation completed

The following passed on 2026-12-25:

- 70 Python unit tests.
- TypeScript production build and Vitest + React Testing Library test with lifecycle scripts disabled.
- Python compile for scripts and Manager.
- Helm rendering for Keycloak and Manager PostgreSQL values.
- Terraform `fmt -check` and `validate`.
- `git diff --check`.
- Offline YAML parse for all new manifests.
- step-ca encrypted-key endpoint returned a non-empty `.key` field.
- step-ca roots endpoint returned HTTP 200 and PEM certificate content.
- Pylance/editor diagnostics: no Manager/Python errors.

Warnings seen during tests:

- FastAPI/Starlette TestClient deprecation warning for `httpx` compatibility; functional tests pass.
- SQLite `ResourceWarning` for unclosed database objects in test teardown; not a runtime PostgreSQL issue, but tests should be cleaned up later.

## Current blockers and remaining work

### Must do next before deployment

1. Restore the SSM Kubernetes API tunnel. The live-cluster validation was not completed because `127.0.0.1:6443` was unavailable at the end of the session.
2. Commit/push the changes, then run the Manager image workflow or wait for the `main` push workflow:
   - `gh workflow run manager-image.yml`
3. Ensure these Codespaces Secrets exist:
   - `JWK_KID`
   - `JWK_PROVISIONER_PASSWORD`
   - `STEP_CA_URL`
   - `STEP_CA_FINGERPRINT`
   - existing ZTNaaS variables: `ZONE`, Cloudflare, AWS, etc.
4. Run `./scripts/install-infra-apps.py` with a valid six-digit MFA code.
   - `STAGE=staging` tracks the `develop` branch in Argo CD.
   - `STAGE=production` tracks the `main` branch in Argo CD.
5. Verify Argo CD reaches Healthy for:
   - step-issuer
   - keycloak
   - manager-db
   - spn
   - manager
6. Verify Manager Pod image pull and startup, then check `/healthz` and `/docs` through the public hostname.

Argo CD, Grafana, and Keycloak administrator passwords are generated and persisted as Kubernetes `initial-admin-secret` resources; they are not Codespaces Secrets.

### Live-cluster checks not yet run

```bash
kubectl get applications -n argocd
kubectl get pods -n identity
kubectl get pods -n manager
kubectl get pods -n spn
kubectl get certificate,stepissuer -n spn
kubectl get secret -n spn spn-manager-tls spn-hub-tls spn-inventory-config
kubectl logs -n spn statefulset/spn-inventory --all-containers
kubectl logs -n spn deployment/spn-hub
kubectl logs -n spn deployment/spn-gateway --all-containers
kubectl logs -n spn deployment/spn-manager
```

Expected initial behavior:

- Inventory and Hub become Ready.
- SPN Gateway no longer panics about `At least one certificate must be configured`.
- Manager starts against PostgreSQL and Keycloak.
- `spn-manager.master-on.${ZONE}` serves Manager API and Keycloak under `/auth`.

### Known implementation risks to review live

1. The Manager image is not built/published in this session; only the workflow file exists.
2. Keycloak chart service name and `/auth` relative path need live verification against Manager's `KEYCLOAK_URL`.
3. Bitnami chart values may differ across chart revisions; pinning is in place, but live Helm sync must be checked.
4. SPN Gateway routing chain is populated by the Inventory bootstrap Secret. Existing runtime Inventory data is preserved on rerun, but only the master realm's cert/key fields are refreshed; structural route changes to an already-populated Secret are not merged. For first deploy this is fine. For schema/routing changes, delete/rebuild the Secret or add migration logic.
5. The Manager API performs synchronous external calls and waits up to 10 minutes for BFF server certificates. Convert these to asynchronous jobs/status resources for production scale.
6. Tenant/service/BFF create flows are not fully transactional across external systems. A later failure can leave partial Keycloak, Cloudflare, Inventory, or Kubernetes resources. Add reconciliation/compensation jobs.
7. Revocation removes the provider/consumer CN from Inventory but does not call step-ca certificate revocation. SPN Hub therefore blocks only new selection/configuration; active QUIC behavior and formal CA revocation need live validation.
8. PostgreSQL schema uses `Base.metadata.create_all` rather than Alembic migrations. This is acceptable for initial V1 only.
9. Cloudflare BFF CNAME is proxied. Confirm the record supports the required HTTPS traffic path and that DNS TTL/proxy mode matches SPN Gateway certificate SNI behavior.
10. Keycloak BFF OIDC `requireAuthentication` endpoint fields need an end-to-end spngw test; only schema-level and unit-level behavior is validated.

## Intentionally not included

- JIT public-access control for Argo CD/Grafana. BFFs are continuously reachable after creation.
- Browser e2e tests. Vitest component tests are included.
- Availability management / on-demand provider startup through a cluster manager.
- step-ca formal revocation API integration.
- Alembic production migrations.
- Multi-region/high-availability Keycloak, PostgreSQL, Inventory, or Manager replication.

## Suggested next session order

### SPN Gateway RC verification

- Staging currently deploys `ghcr.io/chip-in-v2/spngw:rc-pr-1` from chip-in-v2/spngw#1.
- Verify that the Gateway presents the server leaf plus intermediate certificate:
  `openssl s_client -connect spn-manager.master-on.${ZONE}:443 -servername spn-manager.master-on.${ZONE} -showcerts`.
- After chip-in-v2/spngw#1 is merged and the main `latest` image is built, change `k8s/spn/gateway.yaml` back from `rc-pr-1` to `latest`.
- Keep this RC override staging-only; do not use it for production.

1. Restore SSM with a valid MFA code and rerun `./scripts/connect-ports.py`.
2. Push changes and publish the Manager image with `gh workflow run manager-image.yml`.
3. Confirm Secret read and BFF server Certificate deletion through live RBAC/cleanup checks.
4. Run `./scripts/install-infra-apps.py` and collect concrete Argo/Pod errors.
5. Verify `spn-inventory`, `spn-hub`, and `spn-gateway` with live certs.
6. Verify Keycloak token issuance and the Manager OIDC JWKS path.
7. Exercise one tenant → service → provider → consumer flow through `/docs` or curl.
8. Exercise one BFF flow and verify Cloudflare DNS, cert-manager Certificate, consumer Deployment, Inventory route, and HTTPS response.
9. Add retries/compensation and async BFF jobs only after the happy path works live.
10. Exercise PKCE login and all dashboard CRUD workflows in staging.

## Quick commands

```bash
# Local validation
/workspaces/ztnaas-vke/.venv/bin/python -m unittest discover -s tests -q
cd manager/web && npm ci --ignore-scripts && npm run build && npm test
terraform -chdir=terraform validate

# Reconnect to k3s
./scripts/connect-ports.py
kubectl get nodes

# Bootstrap
./scripts/install-infra-apps.py

# Observe
kubectl get applications -n argocd
kubectl get pods -n identity
kubectl get pods -n manager
kubectl get pods -n spn
kubectl get certificate -n spn
```
