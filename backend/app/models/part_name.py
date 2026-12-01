from datetime import datetime

from sqlalchemy import Column, JSON, UniqueConstraint
from sqlmodel import Field, SQLModel


class PartName(SQLModel, table=True):
    __tablename__ = "part_name"

    id: int | None = Field(default=None, primary_key=True)
    owner_id: str = Field(index=True, max_length=255)
    organization_id: str = Field(foreign_key="organization.clerk_id", index=True, max_length=255)
    project_file_id: int | None = Field(default=None, foreign_key="project_file.id", index=True)
    name: str = Field(max_length=255)
    notes: str = Field(default="", max_length=2000)
    point: list | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    source_image_url: str = Field(default="", max_length=1024)
    annotation_json: dict | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class PartNameItem(SQLModel, table=True):
    __tablename__ = "part_name_item"
    __table_args__ = (
        UniqueConstraint("part_name_id", "part_id", name="uq_part_name_item_part"),
    )

    id: int | None = Field(default=None, primary_key=True)
    part_name_id: int = Field(foreign_key="part_name.id", index=True)
    part_id: int = Field(foreign_key="part.id", index=True)
    quantity_needed: int = Field(default=1)
    created_at: datetime = Field(default_factory=datetime.utcnow)
