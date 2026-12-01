"""Initial Screwceus API schema.

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "ledger_project",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.String(128), nullable=False),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index("ix_ledger_project_organization_id", "ledger_project", ["organization_id"])

    op.create_table(
        "document_binding",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.String(128), nullable=False),
        sa.Column("cad_system", sa.String(32), nullable=False),
        sa.Column("document_id", sa.String(512), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("ledger_project.id"), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("organization_id", "cad_system", "document_id", name="uq_document_binding_document"),
    )
    op.create_index("ix_document_binding_project_id", "document_binding", ["project_id"])

    op.create_table(
        "tracked_body",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.String(128), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("ledger_project.id"), nullable=False),
        sa.Column("cad_system", sa.String(32), nullable=False),
        sa.Column("document_id", sa.String(512), nullable=False),
        sa.Column("anchor", sa.String(64), nullable=False),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("component_name", sa.String(512), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("instance_count", sa.Integer(), nullable=False),
        sa.Column("fingerprint", JSON, nullable=True),
        sa.Column("last_seen_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.UniqueConstraint("organization_id", "anchor", name="uq_tracked_body_anchor"),
        sa.CheckConstraint("status IN ('live', 'missing', 'retired')", name="ck_tracked_body_status"),
        sa.CheckConstraint("instance_count >= 1", name="ck_tracked_body_instance_count"),
    )
    op.create_index("ix_tracked_body_project_id", "tracked_body", ["project_id"])
    op.create_index("ix_tracked_body_document", "tracked_body", ["organization_id", "cad_system", "document_id"])

    op.create_table(
        "fastener_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("body_id", sa.Integer(), sa.ForeignKey("tracked_body.id", ondelete="CASCADE"), nullable=False),
        sa.Column("spec_key", sa.String(128), nullable=False),
        sa.Column("spec", JSON, nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("basis_holes", JSON, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.UniqueConstraint("body_id", "spec_key", name="uq_fastener_line_body_spec"),
        sa.CheckConstraint("quantity >= 1", name="ck_fastener_line_quantity"),
    )

    op.create_table(
        "capture",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(128), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("ledger_project.id"), nullable=True),
        sa.Column("body_id", sa.Integer(), sa.ForeignKey("tracked_body.id"), nullable=True),
        sa.Column("anchor", sa.String(64), nullable=True),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("intent", JSON, nullable=False),
        sa.Column("effects", JSON, nullable=False),
        sa.Column("result", JSON, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("undone_capture_id", sa.String(36), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint("status IN ('applied', 'undone', 'noop')", name="ck_capture_status"),
    )
    op.create_index("ix_capture_organization_id", "capture", ["organization_id"])
    op.create_index("ix_capture_project_user_created", "capture", ["project_id", "user_id", "created_at"])

    op.create_table(
        "api_token",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("prefix", sa.String(16), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("organization_id", sa.String(128), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("last_used_at", TS, nullable=True),
        sa.Column("revoked_at", TS, nullable=True),
        sa.UniqueConstraint("token_hash", name="uq_api_token_token_hash"),
    )
    op.create_index("ix_api_token_user_id", "api_token", ["user_id"])

    op.create_table(
        "device_code",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("device_code_hash", sa.String(64), nullable=False),
        sa.Column("user_code", sa.String(16), nullable=False),
        sa.Column("client_name", sa.String(256), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("approved_user_id", sa.String(128), nullable=True),
        sa.Column("approved_org_id", sa.String(128), nullable=True),
        sa.Column("approved_at", TS, nullable=True),
        sa.Column("consumed_at", TS, nullable=True),
        sa.UniqueConstraint("device_code_hash", name="uq_device_code_device_code_hash"),
        sa.UniqueConstraint("user_code", name="uq_device_code_user_code"),
    )


def downgrade() -> None:
    op.drop_table("device_code")
    op.drop_table("api_token")
    op.drop_index("ix_capture_project_user_created", table_name="capture")
    op.drop_index("ix_capture_organization_id", table_name="capture")
    op.drop_table("capture")
    op.drop_table("fastener_line")
    op.drop_index("ix_tracked_body_document", table_name="tracked_body")
    op.drop_index("ix_tracked_body_project_id", table_name="tracked_body")
    op.drop_table("tracked_body")
    op.drop_index("ix_document_binding_project_id", table_name="document_binding")
    op.drop_table("document_binding")
    op.drop_index("ix_ledger_project_organization_id", table_name="ledger_project")
    op.drop_table("ledger_project")
