from functools import lru_cache
from pydantic import BaseModel, Field


class Settings(BaseModel):
    database_url: str = Field(alias="DATABASE_URL")
    inventory_url: str = Field("http://spn-inventory.spn.svc.cluster.local:3000/v1", alias="INVENTORY_URL")
    keycloak_url: str = Field("http://keycloak.identity.svc.cluster.local", alias="KEYCLOAK_URL")
    keycloak_admin_user: str = Field(alias="KEYCLOAK_ADMIN_USER")
    keycloak_admin_password: str = Field(alias="KEYCLOAK_ADMIN_PASSWORD")
    oidc_issuer: str = Field(alias="OIDC_ISSUER")
    oidc_jwks_url: str = Field(alias="OIDC_JWKS_URL")
    oidc_audience: str = Field("ztnaas-manager", alias="OIDC_AUDIENCE")
    manager_public_url: str | None = Field(None, alias="MANAGER_PUBLIC_URL")
    zone: str = Field(alias="ZONE")
    cloudflare_api_token: str = Field(alias="CLOUDFLARE_ACCESS_TOKEN")
    cloudflare_zone_id: str = Field(alias="CLOUDFLARE_ZONE_ID")
    aws_region: str = Field(alias="AWS_REGION")
    smtp_user_name: str = Field(min_length=1, alias="SMTP_USER_NAME")
    smtp_password: str = Field(min_length=1, alias="SMTP_PASSWORD")
    recaptcha_site_key: str = Field(
        min_length=1, alias="KEYCLOAK_RECAPTCHA_SITE_KEY"
    )
    recaptcha_secret_key: str = Field(
        min_length=1, alias="KEYCLOAK_RECAPTCHA_SECRET_KEY"
    )
    stage: str = Field("staging", alias="STAGE")
    step_ca_url: str = Field(alias="STEP_CA_URL")
    step_ca_fingerprint: str = Field(alias="STEP_CA_FINGERPRINT")
    jwk_kid: str = Field(alias="JWK_KID")
    jwk_provisioner_password: str = Field(
        "/run/secrets/step-ca/password", alias="JWK_PROVISIONER_PASSWORD_FILE"
    )

    model_config = {"populate_by_name": True}

    @property
    def public_url(self) -> str:
        if self.manager_public_url:
            return self.manager_public_url.rstrip("/")
        return f"https://spn-manager.master-on.{self.zone}"


@lru_cache
def get_settings() -> Settings:
    return Settings.model_validate({name: value for name, value in __import__("os").environ.items()})
