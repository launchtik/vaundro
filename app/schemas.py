import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError

from app.recording import clean_url


def _no_nul(v):
    """Postgres can't store the NUL character, and it is never meant to be in text, so it is dropped."""
    return v.replace("\x00", "") if isinstance(v, str) else v


def _required_name(v, info: ValidationInfo):
    """A name or title: spaces around it are dropped, and it can't be null or blank."""
    if v is None:
        raise PydanticCustomError("required", "{field} can't be empty; send a new {field} or leave it out",
                                  {"field": info.field_name})
    if isinstance(v, str):
        v = _no_nul(v).strip()
        if not v:
            raise PydanticCustomError("blank", "{field} can't be blank", {"field": info.field_name})
    return v


def _optional_text(v):
    """Free text such as a participant: spaces around it dropped; blank means none."""
    if isinstance(v, str):
        return _no_nul(v).strip() or None
    return v


# Names and titles. In update schemas the default None means "leave it as it is"; an explicit null is refused.
Name = Annotated[str, BeforeValidator(_required_name)]
Text = Annotated[str, BeforeValidator(_no_nul)]
OptionalText = Annotated[str | None, BeforeValidator(_optional_text)]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class WorkspaceIn(BaseModel):
    name: Name = Field(max_length=200)
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9-]*$")


class WorkspaceOut(ORM):
    id: uuid.UUID
    name: str
    slug: str
    created_at: datetime


class ProjectIn(BaseModel):
    name: Name = Field(max_length=200)
    description: OptionalText = None


class ProjectUpdate(BaseModel):
    name: Name = Field(default=None, max_length=200)
    description: OptionalText = None


class ProjectOut(ORM):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    description: str | None
    private: bool = False  # only workspace owners and the people on the project see it
    created_at: datetime


class TranscriptIn(BaseModel):
    title: Name = Field(max_length=300)
    body: Text = Field(min_length=1)
    participant: OptionalText = Field(default=None, max_length=200)
    interview_date: date | None = None
    # Detect VTT/SRT/"Name: text" structure in pasted text. Set false to keep it verbatim.
    parse: bool = True
    # Link to the team's own copy of the recording (http/https). Vaundro stores only the link.
    recording_url: str | None = None
    # Text already in the project is refused with 409; true adds it anyway.
    allow_duplicate: bool = False

    @field_validator("recording_url")
    @classmethod
    def check_recording_url(cls, v: str | None) -> str | None:
        return clean_url(v)


class TranscriptUpdate(BaseModel):
    title: Name = Field(default=None, max_length=300)
    participant: OptionalText = Field(default=None, max_length=200)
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
    # Held back as a duplicate (see duplicate_of / error); send again with duplicates=allow to add it anyway.
    skipped: bool = False
    duplicate_of: uuid.UUID | None = None
    note: str | None = None        # e.g. added on purpose although it is a duplicate
    batch_id: uuid.UUID | None = None
    speakers: list[str] = []
    length_ms: int | None = None


class TagIn(BaseModel):
    name: Name = Field(max_length=120)
    project_id: uuid.UUID | None = None  # omit for a workspace-wide tag
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    description: OptionalText = None


class TagUpdate(BaseModel):
    name: Name = Field(default=None, max_length=120)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    description: OptionalText = None


class TagOut(ORM):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    name: str
    color: str | None
    description: str | None = None


class TagWithCount(TagOut):
    highlight_count: int = 0
    # How widely the tag is spread (app/spread.py): distinct interviews, and the participants named on them
    # (an interview with no participant name counts as one participant).
    interview_count: int = 0
    participant_count: int = 0


class HighlightIn(BaseModel):
    transcript_id: uuid.UUID
    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)
    note: OptionalText = None
    tag_ids: list[uuid.UUID] = []


class HighlightUpdate(BaseModel):
    note: OptionalText = None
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


class ImportDuplicate(BaseModel):
    row: int
    message: str
    existing_highlight_id: uuid.UUID | None = None
    added_anyway: bool = False


class ImportUnmatched(BaseModel):
    """A highlight kept without an interview, and why it couldn't be placed in one."""
    row: int
    source: str | None
    reason: str


class ImportSource(BaseModel):
    """A source name in the CSV's transcript column, and the interview its rows went to."""
    name: str
    rows: int
    placed: int
    transcript_id: uuid.UUID | None = None
    transcript_title: str | None = None
    chosen: bool = False   # matched because source_map chose it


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
    duplicates: list[ImportDuplicate] = []
    unmatched: list[ImportUnmatched] = []
    sources: list[ImportSource] = []
    times_kept: int = 0
    batch_id: uuid.UUID | None = None


class ImportBatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    kind: str
    label: str
    status: str
    report: dict
    created_at: datetime
    undone_at: datetime | None = None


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
    question: Text = Field(..., min_length=1, max_length=2000)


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


class BinItemOut(BaseModel):
    """Something in a workspace's recycle bin (app/recycle_bin.py)."""
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    kind: str  # project | transcript | highlight | tag | report | decision
    item_id: uuid.UUID
    project_id: uuid.UUID | None
    title: str
    detail: str | None
    deleted_at: datetime
    purge_after: datetime


class BinRestoredOut(BaseModel):
    kind: str
    item_id: uuid.UUID
