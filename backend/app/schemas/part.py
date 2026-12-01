from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class PartCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type: str = Field(min_length=1, max_length=100)
    dimensions: dict
    notes: str = Field(default="", max_length=2000)


class PartUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    type: str | None = Field(default=None, min_length=1, max_length=100)
    dimensions: dict | None = None
    notes: str | None = Field(default=None, max_length=2000)


class PartRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: str
    organization_id: str
    name: str
    type: str
    dimensions: dict
    notes: str
    created_at: datetime
    updated_at: datetime


class PartNameItemCreate(BaseModel):
    type: str = Field(min_length=1, max_length=100)
    dimensions: dict
    quantity_needed: int = Field(default=1, ge=1)


class PartNameCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    notes: str = Field(default="", max_length=2000)
    items: list[PartNameItemCreate] = Field(min_length=1)


class PartNameItemRead(BaseModel):
    id: int
    part_name_id: int
    part_id: int
    quantity_needed: int
    created_at: datetime
    part: PartRead


class PartNameSummary(BaseModel):
    id: int
    name: str
    notes: str
    point: list[float] | None = None


class PartNameRead(BaseModel):
    id: int
    owner_id: str
    organization_id: str
    project_file_id: int | None
    name: str
    notes: str
    point: list[float] | None = None
    created_at: datetime
    updated_at: datetime
    items: list[PartNameItemRead]
