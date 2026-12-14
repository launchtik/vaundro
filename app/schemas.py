import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.recording import clean_url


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


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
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
    participant: str | None = Field(default=None, max_length=200)
    interview_date: date | None = None
    # Detect VTT/SRT/"Name: text" structure in pasted text. Set false to keep it verbatim.
    parse: bool = True
    # Link to the team's own copy of the recording (http/https). Vaundro stores only the link.
    recording_url: str | None = None

    @field_validator("recording_url")
    @classmethod
    def check_recording_url(cls, v: str | None) -> str | None:
        return clean_url(v)


class TranscriptUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    participant: str | None = Field(default=None, max_length=200)
    interview_date: date | None = None
    recording_url: str | None = None  # null or "" removes the link

    @field_validator("recording_url")
    @classmethod
    def check_recording_url(cls, v: str | None) -> str | None:
        return clean_url(v)


class TranscriptOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    participant: str | None
    interview_date: date | None
    source: str
    source_ref: str | None
    recording_url: str | None = None
    body: str
    segments: list | None
    created_at: datetime


class TranscriptSummary(ORM):
    id: uuid.UUID
    title: str
    participant: str | None
    interview_date: date | None
    source: str
    recording_url: str | None = None
    created_at: datetime


class UploadResult(BaseModel):
    filename: str
    ok: bool
    transcript: TranscriptSummary | None = None
    format: str | None = None
    error: str | None = None


class TagIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    project_id: uuid.UUID | None = None  # omit for a workspace-wide tag
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    description: str | None = None


class TagUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    description: str | None = None


class TagOut(ORM):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    name: str
    color: str | None
    description: str | None = None


class TagWithCount(TagOut):
    highlight_count: int = 0


class HighlightIn(BaseModel):
    transcript_id: uuid.UUID
    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)
    note: str | None = None
    tag_ids: list[uuid.UUID] = []


class HighlightUpdate(BaseModel):
    note: str | None = None
    tag_ids: list[uuid.UUID] | None = None  # replaces the highlight's tags when given


class HighlightOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    transcript_id: uuid.UUID | None
    start_offset: int | None
    end_offset: int | None
    start_ms: int | None = None
    # Opens the team's own recording at this quote (where its host allows a start time); null without one.
    recording_link: str | None = None
    text: str
    note: str | None
    source: str
    tags: list[TagOut]
    created_at: datetime


class SearchHit(BaseModel):
    kind: str  # "transcript" | "highlight"
    id: uuid.UUID
    project_id: uuid.UUID
    transcript_id: uuid.UUID | None
    title: str
    snippet: str
    rank: float


class ImportRowError(BaseModel):
    row: int  # 1-based data row number (header row excluded)
    message: str


class ImportReport(BaseModel):
    dry_run: bool
    rows: int
    created: int
    skipped_duplicates: int
    linked_to_transcript: int
    unlinked: int
    tags_created: list[str]
    mapping: dict[str, str]
    unmapped_headers: list[str]
    errors: list[ImportRowError]


# --- AI ------------------------------------------------------------------------

class AISettingsIn(BaseModel):
    # anthropic | openai (any OpenAI-compatible server: Ollama, vLLM, LM Studio, OpenAI …) | azure (Azure OpenAI)
    provider: str = "anthropic"
    model: str | None = Field(None, max_length=200)  # azure: the deployment name
    # openai: the server, e.g. http://localhost:11434/v1. azure: the resource endpoint, e.g.
    # https://my-resource.openai.azure.com (a full deployment URL is accepted too).
    # Changing the provider or this URL drops the saved key, so a key never goes to a new server unasked.
    base_url: str | None = Field(None, max_length=1000)
    api_version: str | None = Field(None, max_length=40)  # azure only; empty = Azure's v1 API
    # Leave out (or null) to keep the saved key. Write-only: never returned.
    api_key: str | None = Field(None, max_length=500)


class AISettingsOut(BaseModel):
    provider: str
    model: str
    base_url: str | None = None  # providers "openai" and "azure"
    api_version: str | None = None  # "azure" only
    has_key: bool
    key_hint: str | None
    source: str  # "workspace" (key saved here), "server" (env), or "none"
    can_save_keys: bool  # False until SECRET_KEY is set on the server
    notice: str | None = None  # set after a save that changed something the caller should know about


class AskIn(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)


class AIResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    project_id: uuid.UUID
    transcript_id: uuid.UUID | None
    kind: str
    question: str | None
    result: dict
    provider: str
    model: str
    created_at: datetime


class ThemeTagOut(BaseModel):
    tag_id: uuid.UUID
    tag_name: str
    tagged: int


class MembershipOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    role: str


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str | None
    token_scope: str | None
    workspaces: list[MembershipOut]


class AuditEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime
    action: str
    actor_email: str | None
    target: str | None
    details: dict
    ip: str | None
    workspace_id: uuid.UUID | None


class TranscriptViewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime
    transcript_id: uuid.UUID | None
    transcript_title: str | None
    project_id: uuid.UUID | None
    actor_email: str | None
    via: str
    ip: str | None
