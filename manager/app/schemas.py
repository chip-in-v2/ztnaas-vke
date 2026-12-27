from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .database import EndpointStatus


class TenantCreate(BaseModel):
    name: str = Field(min_length=1, max_length=63)
    title: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if value == "master" or not value[0].isalnum() or not value.replace("-", "").isalnum() or value.lower() != value:
            raise ValueError("tenant name must be lowercase letters, numbers, and hyphens")
        return value


class TenantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    name: str
    title: str
    owner_subject: str
    keycloak_realm: str
    created_at: datetime


class ServiceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=63, pattern=r"^[a-z0-9](?:[-a-z0-9]*[a-z0-9])?$")
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    hub: str = Field("hub1", max_length=63)


class ServiceResponse(ServiceCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int


class ServiceUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None


class UserInvite(BaseModel):
    email: str = Field(
        min_length=3,
        max_length=320,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )
    first_name: str = Field(min_length=1, max_length=200)
    last_name: str = Field(min_length=1, max_length=200)
    role: str = Field(pattern=r"^(TenantOwner|TenantManager|TenantUser)$")
    redirect_uri: str = Field(pattern=r"^https://")


class UserStateUpdate(BaseModel):
    enabled: bool


class EndpointCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    common_name: str = Field(min_length=1, max_length=255)


class EndpointResponse(EndpointCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: EndpointStatus
    created_at: datetime


class CertificateTokenResponse(BaseModel):
    token: str
    expires_in_seconds: int = 300
    ca_url: str
    root_ca_fingerprint: str


class BffCreate(BaseModel):
    name: str = Field(min_length=1, max_length=63, pattern=r"^[a-z0-9](?:[-a-z0-9]*[a-z0-9])?$")
    service_id: int = Field(gt=0)
    common_name: str = Field(min_length=1, max_length=255)
    use_keycloak: bool = True


class BffResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    hostname: str
    upstream: str
    keycloak_client_id: str
