"""Reading and saving a workspace's AI settings. The API key is write-only."""
import logging
import os
import uuid

from sqlalchemy.orm import Session

from app.ai.keys import KeyStoreError, encrypt_key, key_hint
from app.ai.providers import DEFAULT_ANTHROPIC_MODEL, PROVIDERS, AIError
from app.config import get_settings
from app.models import AIResult, Highlight, Project, WorkspaceAISettings
from app.schemas import AISettingsOut

log = logging.getLogger("vaundro.ai")


def can_save_keys() -> bool:
    s = get_settings().secret_key
    return bool(s and s.get_secret_value())


def read(db: Session, workspace_id: uuid.UUID) -> AISettingsOut:
    s = get_settings()
    row = db.get(WorkspaceAISettings, workspace_id)
    provider = (row.provider if row and row.api_key_encrypted else None) or s.ai_provider
    model = (row.model if row else None) or s.ai_model or (DEFAULT_ANTHROPIC_MODEL if provider == "anthropic" else "fake-1")
    if row and row.api_key_encrypted:
        source, hint = "workspace", row.key_hint
    elif provider == "fake" or s.ai_api_key is not None or (provider == "anthropic" and os.environ.get("ANTHROPIC_API_KEY")):
        source, hint = "server", None
    else:
        source, hint = "none", None
    return AISettingsOut(provider=provider, model=model, has_key=source != "none", key_hint=hint, source=source,
                         can_save_keys=can_save_keys())


def save(db: Session, workspace_id: uuid.UUID, provider: str, model: str | None, api_key: str | None) -> AISettingsOut:
    if provider not in PROVIDERS - {"fake"}:
        raise AIError(f"Unsupported provider {provider!r}. Supported: anthropic.", 422)
    row = db.get(WorkspaceAISettings, workspace_id) or WorkspaceAISettings(workspace_id=workspace_id)
    row.provider = provider
    row.model = (model or "").strip() or None
    api_key = (api_key or "").strip()
    if api_key:
        try:
            row.api_key_encrypted = encrypt_key(api_key)
        except KeyStoreError as e:
            raise AIError(str(e), 400)
        row.key_hint = key_hint(api_key)
    db.add(row)
    db.commit()
    log.info("AI settings saved for workspace %s (key %s)", workspace_id, "updated" if api_key else "unchanged")
    return read(db, workspace_id)


def clear(db: Session, workspace_id: uuid.UUID) -> None:
    row = db.get(WorkspaceAISettings, workspace_id)
    if row is not None:
        db.delete(row)
        db.commit()


def save_theme_as_tag(db: Session, project: Project, result: AIResult, index: int):
    """Turn one AI theme into a project tag on its highlights. Returns (tag, newly tagged count)."""
    from app import services

    if result.project_id != project.id or result.kind != "themes":
        raise AIError("theme result not found", 404)
    themes = result.result.get("themes", [])
    if not 0 <= index < len(themes):
        raise AIError("theme not found", 404)
    theme = themes[index]
    tag = services.get_or_create_tag(db, project, theme["name"])
    ids = [uuid.UUID(h["id"]) for h in theme.get("highlights", [])]
    tagged = 0
    for h in db.query(Highlight).filter(Highlight.id.in_(ids), Highlight.project_id == project.id):
        if tag not in h.tags:
            h.tags.append(tag)
            tagged += 1
    db.commit()
    return tag, tagged
