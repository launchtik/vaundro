import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9-]*$")


class WorkspaceOut(ORM):
    id: uuid.UUID
    name: str
    slug: str
    created_at: datetime


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None


class ProjectOut(ORM):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    description: str | None
    created_at: datetime


class TranscriptIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1)
    participant: str | None = None
    interview_date: date | None = None


class TranscriptOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    participant: str | None
    interview_date: date | None
    source: str
    body: str
    segments: list | None
    created_at: datetime


class TranscriptSummary(ORM):
    id: uuid.UUID
    title: str
    participant: str | None
    interview_date: date | None
    source: str
    created_at: datetime


class TagIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    project_id: uuid.UUID | None = None  # omit for a workspace-wide tag
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    description: str | None = None


class TagOut(ORM):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    name: str
    color: str | None


class HighlightIn(BaseModel):
    transcript_id: uuid.UUID
    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)
    note: str | None = None
    tag_ids: list[uuid.UUID] = []


class HighlightOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    transcript_id: uuid.UUID | None
    start_offset: int | None
    end_offset: int | None
    text: str
    note: str | None
    source: str
    tags: list[TagOut]
    created_at: datetime


class SearchHit(BaseModel):
    kind: str  # "transcript" | "highlight"
    id: uuid.UUID
    title: str
    snippet: str
    rank: float
