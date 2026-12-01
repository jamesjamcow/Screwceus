"""Database tables. Every name is prefixed or chosen so it cannot collide with the legacy app's
tables that still live in the same Neon database."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlmodel import Field, SQLModel

JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
TZDateTime = sa.DateTime(timezone=True)

TABLE_NAMES = frozenset(
    {"ledger_project", "document_binding", "tracked_body", "fastener_line", "capture", "api_token", "device_code"}
)


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime | None) -> datetime | None:
    """SQLite drops tzinfo on the way back; every stored datetime is UTC."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def iso(value: datetime | None) -> str | None:
    value = as_utc(value)
    return value.isoformat() if value else None


class LedgerProject(SQLModel, table=True):
    __tablename__ = "ledger_project"

    id: int | None = Field(default=None, primary_key=True)
    organization_id: str = Field(index=True, max_length=128)
    name: str = Field(max_length=512)
    created_by: str = Field(max_length=128)
    created_at: datetime = Field(default_factory=utcnow, sa_type=TZDateTime)


class DocumentBinding(SQLModel, table=True):
    __tablename__ = "document_binding"
    __table_args__ = (
        sa.UniqueConstraint("organization_id", "cad_system", "document_id", name="uq_document_binding_document"),
    )

    id: int | None = Field(default=None, primary_key=True)
    organization_id: str = Field(max_length=128)
    cad_system: str = Field(max_length=32)
    document_id: str = Field(max_length=512)
    project_id: int = Field(foreign_key="ledger_project.id", index=True)
    created_at: datetime = Field(default_factory=utcnow, sa_type=TZDateTime)


class TrackedBody(SQLModel, table=True):
    __tablename__ = "tracked_body"
    __table_args__ = (
        sa.UniqueConstraint("organization_id", "anchor", name="uq_tracked_body_anchor"),
        sa.CheckConstraint("status IN ('live', 'missing', 'retired')", name="ck_tracked_body_status"),
        sa.CheckConstraint("instance_count >= 1", name="ck_tracked_body_instance_count"),
        sa.Index("ix_tracked_body_document", "organization_id", "cad_system", "document_id"),
    )

    id: int | None = Field(default=None, primary_key=True)
    organization_id: str = Field(max_length=128)
    project_id: int = Field(foreign_key="ledger_project.id", index=True)
    cad_system: str = Field(max_length=32)
    document_id: str = Field(max_length=512)
    anchor: str = Field(max_length=64)
    name: str = Field(max_length=512)
    component_name: str = Field(default="", max_length=512)
    status: str = Field(default="live", max_length=16)
    instance_count: int = 1
    fingerprint: dict[str, Any] | None = Field(default=None, sa_type=JSONType)
    last_seen_at: datetime | None = Field(default=None, sa_type=TZDateTime)
    created_at: datetime = Field(default_factory=utcnow, sa_type=TZDateTime)
    updated_at: datetime = Field(default_factory=utcnow, sa_type=TZDateTime)


class FastenerLine(SQLModel, table=True):
    __tablename__ = "fastener_line"
    __table_args__ = (
        sa.UniqueConstraint("body_id", "spec_key", name="uq_fastener_line_body_spec"),
        sa.CheckConstraint("quantity >= 1", name="ck_fastener_line_quantity"),
    )

    id: int | None = Field(default=None, primary_key=True)
    body_id: int = Field(sa_column=sa.Column(sa.Integer, sa.ForeignKey("tracked_body.id", ondelete="CASCADE"),
                                             nullable=False))
    spec_key: str = Field(max_length=128)
    spec: dict[str, Any] = Field(sa_type=JSONType)
    quantity: int
    basis_holes: list[dict[str, Any]] | None = Field(default=None, sa_type=JSONType)
    created_at: datetime = Field(default_factory=utcnow, sa_type=TZDateTime)
    updated_at: datetime = Field(default_factory=utcnow, sa_type=TZDateTime)


class Capture(SQLModel, table=True):
    """One command as the client sent it, with the ledger deltas it caused and the result it got.

    `id` is the client's capture_id, which makes commands idempotent. `anchor` is the request's
    `body.anchor`, kept so a replay with a different body is detected without a join.
    """

    __tablename__ = "capture"
    __table_args__ = (
        sa.CheckConstraint("status IN ('applied', 'undone', 'noop')", name="ck_capture_status"),
        sa.Index("ix_capture_project_user_created", "project_id", "user_id", "created_at"),
    )

    id: str = Field(primary_key=True, max_length=36)
    organization_id: str = Field(max_length=128, index=True)
    user_id: str = Field(max_length=128)
    project_id: int | None = Field(default=None, foreign_key="ledger_project.id")
    body_id: int | None = Field(default=None, foreign_key="tracked_body.id")
    anchor: str | None = Field(default=None, max_length=64)
    text: str = ""
    intent: dict[str, Any] = Field(sa_type=JSONType)
    effects: list[dict[str, Any]] = Field(default_factory=list, sa_type=JSONType)
    result: dict[str, Any] = Field(default_factory=dict, sa_type=JSONType)
    status: str = Field(max_length=16)
    undone_capture_id: str | None = Field(default=None, max_length=36)
    created_at: datetime = Field(default_factory=utcnow, sa_type=TZDateTime)


class ApiToken(SQLModel, table=True):
    __tablename__ = "api_token"
    __table_args__ = (sa.UniqueConstraint("token_hash", name="uq_api_token_token_hash"),)

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str = Field(max_length=64)
    prefix: str = Field(max_length=16)
    user_id: str = Field(max_length=128, index=True)
    organization_id: str = Field(max_length=128)
    name: str = Field(default="", max_length=256)
    created_at: datetime = Field(default_factory=utcnow, sa_type=TZDateTime)
    last_used_at: datetime | None = Field(default=None, sa_type=TZDateTime)
    revoked_at: datetime | None = Field(default=None, sa_type=TZDateTime)


class DeviceCode(SQLModel, table=True):
    __tablename__ = "device_code"
    __table_args__ = (
        sa.UniqueConstraint("device_code_hash", name="uq_device_code_device_code_hash"),
        sa.UniqueConstraint("user_code", name="uq_device_code_user_code"),
    )

    id: int | None = Field(default=None, primary_key=True)
    device_code_hash: str = Field(max_length=64)
    user_code: str = Field(max_length=16)
    client_name: str = Field(default="", max_length=256)
    created_at: datetime = Field(default_factory=utcnow, sa_type=TZDateTime)
    expires_at: datetime = Field(sa_type=TZDateTime)
    approved_user_id: str | None = Field(default=None, max_length=128)
    approved_org_id: str | None = Field(default=None, max_length=128)
    approved_at: datetime | None = Field(default=None, sa_type=TZDateTime)
    consumed_at: datetime | None = Field(default=None, sa_type=TZDateTime)
