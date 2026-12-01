"""move project labels to part names

Revision ID: 0012_part_name_labels
Revises: 0011_part_names
Create Date: 2026-07-02
"""

from alembic import op
import sqlalchemy as sa


revision = "0012_part_name_labels"
down_revision = "0011_part_names"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("part_name", sa.Column("point", sa.JSON(), nullable=True))
    op.add_column(
        "part_name",
        sa.Column("source_image_url", sa.String(length=1024), nullable=False, server_default=""),
    )
    op.add_column("part_name", sa.Column("annotation_json", sa.JSON(), nullable=True))

    op.execute(
        sa.text(
            """
            INSERT INTO part_name (
                owner_id, organization_id, project_file_id, name, notes,
                point, source_image_url, annotation_json, created_at, updated_at
            )
            SELECT project_part.owner_id,
                   project_part.organization_id,
                   project_part.project_file_id,
                   part.name,
                   project_part.notes,
                   project_part.point,
                   project_part.source_image_url,
                   project_part.annotation_json,
                   project_part.created_at,
                   CURRENT_TIMESTAMP
            FROM project_part
            JOIN part ON part.id = project_part.part_id
            WHERE project_part.part_name_id IS NULL
            """
        )
    )

    op.execute(
        sa.text(
            """
            UPDATE part_name
            SET point = (
                    SELECT project_part.point
                    FROM project_part
                    WHERE project_part.part_name_id = part_name.id
                      AND project_part.point IS NOT NULL
                    ORDER BY project_part.created_at
                    LIMIT 1
                ),
                source_image_url = COALESCE((
                    SELECT project_part.source_image_url
                    FROM project_part
                    WHERE project_part.part_name_id = part_name.id
                      AND project_part.source_image_url != ''
                    ORDER BY project_part.created_at
                    LIMIT 1
                ), source_image_url),
                annotation_json = (
                    SELECT project_part.annotation_json
                    FROM project_part
                    WHERE project_part.part_name_id = part_name.id
                      AND project_part.annotation_json IS NOT NULL
                    ORDER BY project_part.created_at
                    LIMIT 1
                )
            WHERE EXISTS (
                SELECT 1 FROM project_part
                WHERE project_part.part_name_id = part_name.id
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            INSERT INTO part_name_item (part_name_id, part_id, quantity_needed, created_at)
            SELECT COALESCE(
                       project_part.part_name_id,
                       (
                           SELECT part_name.id
                           FROM part_name
                           WHERE part_name.project_file_id = project_part.project_file_id
                             AND part_name.organization_id = project_part.organization_id
                             AND part_name.owner_id = project_part.owner_id
                             AND part_name.name = part.name
                             AND part_name.created_at = project_part.created_at
                           ORDER BY part_name.id DESC
                           LIMIT 1
                       )
                   ),
                   project_part.part_id,
                   project_part.quantity_needed,
                   project_part.created_at
            FROM project_part
            JOIN part ON part.id = project_part.part_id
            WHERE NOT EXISTS (
                SELECT 1 FROM part_name_item
                WHERE part_name_item.part_name_id = COALESCE(
                          project_part.part_name_id,
                          (
                              SELECT part_name.id
                              FROM part_name
                              WHERE part_name.project_file_id = project_part.project_file_id
                                AND part_name.organization_id = project_part.organization_id
                                AND part_name.owner_id = project_part.owner_id
                                AND part_name.name = part.name
                                AND part_name.created_at = project_part.created_at
                              ORDER BY part_name.id DESC
                              LIMIT 1
                          )
                      )
                  AND part_name_item.part_id = project_part.part_id
            )
            """
        )
    )

    op.drop_table("project_part")


def downgrade() -> None:
    op.create_table(
        "project_part",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("project_file_id", sa.Integer(), nullable=False),
        sa.Column("part_id", sa.Integer(), nullable=False),
        sa.Column("part_name_id", sa.Integer(), nullable=True),
        sa.Column("owner_id", sa.String(length=255), nullable=False),
        sa.Column("organization_id", sa.String(length=255), nullable=False),
        sa.Column("point", sa.JSON(), nullable=True),
        sa.Column("notes", sa.String(length=2000), nullable=False, server_default=""),
        sa.Column("quantity_needed", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_image_url", sa.String(length=1024), nullable=False, server_default=""),
        sa.Column("annotation_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organization.clerk_id"]),
        sa.ForeignKeyConstraint(["owner_id"], ["user.clerk_id"]),
        sa.ForeignKeyConstraint(["part_id"], ["part.id"]),
        sa.ForeignKeyConstraint(["part_name_id"], ["part_name.id"]),
        sa.ForeignKeyConstraint(["project_file_id"], ["project_file.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_file_id", "part_id", name="uq_project_part"),
    )
    op.create_index(op.f("ix_project_part_project_file_id"), "project_part", ["project_file_id"])
    op.create_index(op.f("ix_project_part_part_id"), "project_part", ["part_id"])
    op.create_index(op.f("ix_project_part_part_name_id"), "project_part", ["part_name_id"])
    op.create_index(op.f("ix_project_part_owner_id"), "project_part", ["owner_id"])
    op.create_index(op.f("ix_project_part_organization_id"), "project_part", ["organization_id"])

    op.execute(
        sa.text(
            """
            INSERT INTO project_part (
                project_file_id, part_id, part_name_id, owner_id, organization_id,
                point, notes, quantity_needed, source_image_url, annotation_json, created_at
            )
            SELECT part_name.project_file_id,
                   part_name_item.part_id,
                   part_name.id,
                   part_name.owner_id,
                   part_name.organization_id,
                   part_name.point,
                   part_name.notes,
                   part_name_item.quantity_needed,
                   part_name.source_image_url,
                   part_name.annotation_json,
                   part_name_item.created_at
            FROM part_name_item
            JOIN part_name ON part_name.id = part_name_item.part_name_id
            WHERE part_name.project_file_id IS NOT NULL
            """
        )
    )

    op.drop_column("part_name", "annotation_json")
    op.drop_column("part_name", "source_image_url")
    op.drop_column("part_name", "point")
