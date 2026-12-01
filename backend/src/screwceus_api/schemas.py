"""Wire models for the `/v1` API (docs/contracts.md section 2)."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from screwceus_fasteners import FastenerSpec, Fingerprint, HoleGroup, Intent


class DocumentRef(BaseModel):
    cad_system: str = Field(min_length=1, max_length=32)
    document_id: str = Field(min_length=1, max_length=512)
    name: str = Field(default="", max_length=512)


class BodyIn(BaseModel):
    anchor: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=512)
    component_name: str = Field(default="", max_length=512)
    instance_count: int = Field(default=1, ge=1, le=100_000)
    fingerprint: Fingerprint | None = None


class LineOut(BaseModel):
    spec_key: str
    spec: FastenerSpec
    label: str
    quantity: int
    basis_holes: list[HoleGroup] | None
    updated_at: str


class BodyOut(BaseModel):
    anchor: str
    name: str
    component_name: str
    status: Literal["live", "missing", "retired"]
    instance_count: int
    fingerprint: Fingerprint | None
    lines: list[LineOut]
    last_seen_at: str | None


class ProjectOut(BaseModel):
    id: int
    name: str


class CommandIn(BaseModel):
    capture_id: UUID
    document: DocumentRef
    body: BodyIn | None = None
    text: str = Field(default="", max_length=2000)
    intent: Intent
    holes: list[HoleGroup] | None = None


class CommandResult(BaseModel):
    capture_id: str
    status: Literal["applied", "undone", "noop"]
    summary: str
    body: BodyOut | None
    undone_capture_id: str | None


class ResolveOut(BaseModel):
    project: ProjectOut
    created: bool


class DocumentBodiesOut(BaseModel):
    project: ProjectOut | None
    bodies: list[BodyOut]


class ReconcileIn(BaseModel):
    document: DocumentRef
    complete: bool
    bodies: list[BodyIn]


class ReconcileOut(BaseModel):
    bodies: list[BodyOut]
    marked_missing: list[str]
    revived: list[str]


class CopyIn(BaseModel):
    document: DocumentRef
    from_anchor: str = Field(min_length=1, max_length=64)
    to: BodyIn


class BomBody(BaseModel):
    anchor: str
    name: str
    quantity: int
    instance_count: int
    subtotal: int


class BomLine(BaseModel):
    spec_key: str
    label: str
    spec: FastenerSpec
    total: int
    by_body: list[BomBody]


class BomOut(BaseModel):
    project: ProjectOut
    lines: list[BomLine]


class MeOut(BaseModel):
    user_id: str
    organization_id: str
    auth: Literal["clerk", "pat"]


class DeviceCodeIn(BaseModel):
    client_name: str = Field(default="", max_length=256)


class DeviceCodeOut(BaseModel):
    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: str
    expires_in: int
    interval: int


class DeviceApproveIn(BaseModel):
    user_code: str = Field(min_length=1, max_length=32)


class DeviceTokenIn(BaseModel):
    device_code: str = Field(min_length=1, max_length=256)


class DeviceTokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"


class TokenOut(BaseModel):
    id: int
    name: str
    prefix: str
    created_at: str
    last_used_at: str | None
    revoked_at: str | None
