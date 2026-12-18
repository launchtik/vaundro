"""Reading and saving a workspace's AI settings. The API key is write-only."""
import logging
import os
import uuid

from sqlalchemy.orm import Session

from app.ai.keys import KeyStoreError, encrypt_key, key_hint
from app.ai.providers import DEFAULT_ANTHROPIC_MODEL, PROVIDERS, AIError, workspace_configured
from app.config import get_settings
from app.models import AIResult, Highlight, Project, WorkspaceAISettings
from app.schemas import AISettingsOut

log = logging.getLogger("vaundro.ai")


def can_save_keys() -> bool:
    s = get_settings().secret_key
    return bool(s and s.get_secret_value())


def _default_model(provider: str) -> str:
    return {"anthropic": DEFAULT_ANTHROPIC_MODEL, "fake": "fake-1"}.get(provider, "")


def _server_ready(s) -> bool:
    """Whether the server's own AI settings (env) can run AI without a workspace key."""
    p = s.ai_provider
    has_key = s.ai_api_key is not None or bool(os.environ.get(
        {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "azure": "AZURE_OPENAI_API_KEY"}.get(p, "")))
    if p == "fake":
        return True
    if p == "openai":  # a local server such as Ollama needs no key
        return has_key or bool(s.ai_base_url)
    if p == "azure":
        return has_key and bool(s.ai_base_url)
    return has_key


def read(db: Session, workspace_id: uuid.UUID, notice: str | None = None) -> AISettingsOut:
    s = get_settings()
    row = db.get(WorkspaceAISettings, workspace_id)
    if workspace_configured(row):
        return AISettingsOut(provider=row.provider, model=row.model or _default_model(row.provider),
                             base_url=row.base_url, api_version=row.api_version, has_key=bool(row.api_key_encrypted),
                             key_hint=row.key_hint, source="workspace", can_save_keys=can_save_keys(), notice=notice)
    provider = s.ai_provider
    model = (row.model if row else None) or s.ai_model or _default_model(provider)
    # The server's own AI address is not shown to workspace members: it may be an internal one.
    ready = _server_ready(s)
    return AISettingsOut(provider=provider, model=model, has_key=ready, key_hint=None,
                         source="server" if ready else "none", can_save_keys=can_save_keys(), notice=notice)


def save(db: Session, workspace_id: uuid.UUID, provider: str, model: str | None, api_key: str | None,
         base_url: str | None = None, api_version: str | None = None) -> AISettingsOut:
    """Save a workspace's AI settings. Raises AIError (422/400) for anything that can't work.

    A saved key never moves to a new server: when the provider or the server's URL changes and no
    new key comes with the change, the old key is removed (and the answer's `notice` says so).
    """
    from app.ai import endpoints

    provider = (provider or "").strip().lower()
    if provider not in PROVIDERS - {"fake"}:
        raise AIError(f"Unsupported provider {provider!r}. Supported: anthropic, openai (any OpenAI-compatible "
                      "server, such as Ollama, vLLM or LM Studio), azure.", 422)
    from app import org_ai
    if refused := org_ai.check(db, workspace_id, provider, None):  # before any lookup of the server's address
        raise AIError(refused, 422)
    model = (model or "").strip() or None
    api_key = (api_key or "").strip()
    url = version = None
    if provider == "openai":
        url = endpoints.normalize(base_url or "")
        endpoints.check_reachable_from_here(url)
        if not model:
            raise AIError("Enter the model name the server should use, for example llama3.1:8b on Ollama.", 422)
    elif provider == "azure":
        url, deployment, version = endpoints.normalize_azure(base_url or "", api_version)
        endpoints.check_reachable_from_here(url)
        model = model or deployment
        if not model:
            raise AIError("Enter the Azure deployment name.", 422)
    if url and (refused := org_ai.check(db, workspace_id, provider, url)):
        raise AIError(refused, 422)
    row = db.get(WorkspaceAISettings, workspace_id) or WorkspaceAISettings(workspace_id=workspace_id)
    notice = None
    moved = row.provider != provider or (row.base_url or None) != url
    if row.api_key_encrypted and moved and not api_key:
        row.api_key_encrypted = row.key_hint = None
        notice = ("The saved API key was removed because the AI server changed, so it is never sent somewhere "
                  "new. Enter the key again if this server needs one.")
    if provider == "azure" and not api_key and not row.api_key_encrypted:
        raise AIError("Azure OpenAI needs an API key.", 422)
    row.provider, row.model, row.base_url, row.api_version = provider, model, url, version
    if api_key:
        try:
            row.api_key_encrypted = encrypt_key(api_key)
        except KeyStoreError as e:
            raise AIError(str(e), 400)
        row.key_hint = key_hint(api_key)
    db.add(row)
    db.commit()
    log.info("AI settings saved for workspace %s (provider %s, key %s)", workspace_id, provider,
             "updated" if api_key else "removed" if notice else "unchanged")
    return read(db, workspace_id, notice=notice)


def audit_details(saved: AISettingsOut) -> dict:
    """What the activity log keeps about a save: never the key, only where AI now goes."""
    from app.ai.endpoints import host_of
    d = {"provider": saved.provider, "model": saved.model}
    if saved.base_url:
        d["server"] = host_of(saved.base_url)
    if saved.notice:
        d["key_removed"] = True
    return d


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
