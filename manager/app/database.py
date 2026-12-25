from collections.abc import Iterator
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

from .config import get_settings


class Base(DeclarativeBase):
    pass


class EndpointStatus(StrEnum):
    active = "active"
    revoked = "revoked"


class Tenant(Base):
    __tablename__ = "tenants"

    name: Mapped[str] = mapped_column(String(63), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    owner_subject: Mapped[str] = mapped_column(String(255), index=True)
    keycloak_realm: Mapped[str] = mapped_column(String(63), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    services: Mapped[list["Service"]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    bffs: Mapped[list["Bff"]] = relationship(back_populates="tenant", cascade="all, delete-orphan")


class Service(Base):
    __tablename__ = "services"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_name: Mapped[str] = mapped_column(ForeignKey("tenants.name", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(63))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    hub: Mapped[str] = mapped_column(String(63), default="hub1")
    providers: Mapped[list["Provider"]] = relationship(back_populates="service", cascade="all, delete-orphan")
    consumers: Mapped[list["Consumer"]] = relationship(back_populates="service", cascade="all, delete-orphan")
    tenant: Mapped[Tenant] = relationship(back_populates="services")


class EndpointMixin:
    id: Mapped[int] = mapped_column(primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    common_name: Mapped[str] = mapped_column(String(255))
    status: Mapped[EndpointStatus] = mapped_column(String(16), default=EndpointStatus.active)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))


class Provider(EndpointMixin, Base):
    __tablename__ = "providers"

    service: Mapped[Service] = relationship(back_populates="providers")


class Consumer(EndpointMixin, Base):
    __tablename__ = "consumers"

    service: Mapped[Service] = relationship(back_populates="consumers")


class Bff(Base):
    __tablename__ = "bffs"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_name: Mapped[str] = mapped_column(ForeignKey("tenants.name", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(63))
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"), index=True)
    hostname: Mapped[str] = mapped_column(String(253), unique=True)
    upstream: Mapped[str] = mapped_column(String(2048))
    keycloak_client_id: Mapped[str] = mapped_column(String(255))
    tenant: Mapped[Tenant] = relationship(back_populates="bffs")


def get_engine():
    return create_engine(get_settings().database_url, pool_pre_ping=True)


def initialize_database() -> None:
    Base.metadata.create_all(get_engine())


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
