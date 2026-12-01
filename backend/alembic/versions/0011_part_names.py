"""add part name groups

Revision ID: 0011_part_names
Revises: 0010_team_issues
Create Date: 2026-07-02
"""

from alembic import op
import sqlalchemy as sa


revision = "0011_part_names"
down_revision = "0010_team_issues"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "part_name",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.String(length=255), nullable=False),
        sa.Column("organization_id", sa.String(length=255), nullable=False),
        sa.Column("project_file_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("notes", sa.String(length=2000), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["user.clerk_id"]),
        sa.ForeignKeyConstraint(["organization_id"], ["organization.clerk_id"]),
        sa.ForeignKeyConstraint(["project_file_id"], ["project_file.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_part_name_owner_id"), "part_name", ["owner_id"])
    op.create_index(op.f("ix_part_name_organization_id"), "part_name", ["organization_id"])
    op.create_index(op.f("ix_part_name_project_file_id"), "part_name", ["project_file_id"])

    op.create_table(
        "part_name_item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("part_name_id", sa.Integer(), nullable=False),
        sa.Column("part_id", sa.Integer(), nullable=False),
        sa.Column("quantity_needed", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["part_name_id"], ["part_name.id"]),
        sa.ForeignKeyConstraint(["part_id"], ["part.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("part_name_id", "part_id", name="uq_part_name_item_part"),
    )
    op.create_index(op.f("ix_part_name_item_part_name_id"), "part_name_item", ["part_name_id"])
    op.create_index(op.f("ix_part_name_item_part_id"), "part_name_item", ["part_id"])

    op.add_column("project_part", sa.Column("part_name_id", sa.Integer(), nullable=True))
    with op.batch_alter_table("project_part") as batch_op:
        batch_op.create_foreign_key(
            "fk_project_part_part_name_id",
            "part_name",
            ["part_name_id"],
            ["id"],
        )
        batch_op.create_index(op.f("ix_project_part_part_name_id"), ["part_name_id"])


def downgrade() -> None:
    with op.batch_alter_table("project_part") as batch_op:
        batch_op.drop_index(op.f("ix_project_part_part_name_id"))
        batch_op.drop_constraint("fk_project_part_part_name_id", type_="foreignkey")
        batch_op.drop_column("part_name_id")
    op.drop_index(op.f("ix_part_name_item_part_id"), table_name="part_name_item")
    op.drop_index(op.f("ix_part_name_item_part_name_id"), table_name="part_name_item")
    op.drop_table("part_name_item")

    op.drop_index(op.f("ix_part_name_project_file_id"), table_name="part_name")
    op.drop_index(op.f("ix_part_name_organization_id"), table_name="part_name")
    op.drop_index(op.f("ix_part_name_owner_id"), table_name="part_name")
    op.drop_table("part_name")
