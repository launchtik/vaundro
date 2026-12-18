"""Slack notifications (master plan step 71a): a short message in a Slack channel when something happens.

An owner pastes a Slack incoming-webhook address (https://hooks.slack.com/services/...). It is stored as a
``webhook_endpoints`` row with kind 'slack', so it shares the webhook outbox, retries, auto turn-off and log
(app/webhooks.py). The Slack address works for anyone who has it, so it is kept encrypted in ``secret_enc``;
``url`` holds a masked copy for the pages and the activity log.

Messages carry a title, names and a link back to Vaundro, never interview text. A highlight's words go only when
the owner ticked "Include highlight quotes", and private projects only when ticked, the same rules as webhooks.
"""
from __future__ import annotations

import json
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import webhooks
from app.models import WebhookEndpoint, Workspace

HOST = "hooks.slack.com"
EVENTS = {**{k: v for k, v in webhooks.EVENTS.items() if k != "audit.event"},  # the log stream is for webhooks
          "automation.urgent": "A highlight gets the urgent tag (the urgent automation)",
          "automation.review": "A tag reaches the review threshold (the review automation)"}
MAX_CONNECTIONS = 5
PURPOSE = b"vaundro-slack-url:"


def check_url(url: str) -> str:
    """A Slack incoming-webhook address, tidied, or WebhookError."""
    url = (url or "").strip()
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise webhooks.WebhookError("That isn't a valid web address.")
    if (parts.scheme != "https" or parts.hostname != HOST or port not in (None, 443) or parts.username
            or parts.password or parts.query or parts.fragment or not parts.path.startswith("/services/")
            or len(url) > 300):
        raise webhooks.WebhookError("Paste a Slack incoming-webhook address: it starts with "
                                    "https://hooks.slack.com/services/.")
    return url


def masked(url: str) -> str:
    return f"https://{HOST}/services/…{url[-4:]}"


def connections(db: Session, workspace_id) -> list[WebhookEndpoint]:
    return list(db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.workspace_id == workspace_id,
                                                         WebhookEndpoint.kind == "slack")
                           .order_by(WebhookEndpoint.created_at)))


def clean_events(chosen) -> list[str]:
    out = [e for e in EVENTS if e in set(chosen or [])]
    if not out:
        raise webhooks.WebhookError("Pick at least one event to post.")
    return out


def create(db: Session, ws: Workspace, user_id, url: str, events, description: str = "",
           include_quotes: bool = False, include_private: bool = False) -> WebhookEndpoint:
    """Raises WebhookError. The caller audits and commits."""
    from app.ai.keys import available, encrypt_secret
    if not available():
        raise webhooks.WebhookError("Slack needs SECRET_KEY set on this server, so the address can be stored "
                                    "encrypted.")
    if len(connections(db, ws.id)) >= MAX_CONNECTIONS:
        raise webhooks.WebhookError(f"A workspace can have up to {MAX_CONNECTIONS} Slack channels.")
    url = check_url(url)
    webhooks.check_reachable(url)
    ep = WebhookEndpoint(workspace_id=ws.id, kind="slack", url=masked(url), secret_enc=encrypt_secret(url, PURPOSE),
                         description=" ".join((description or "").split())[:200] or None,
                         events=clean_events(events), include_quotes=include_quotes, include_private=include_private,
                         created_by=user_id)
    db.add(ep)
    db.flush()
    return ep


# --- the message --------------------------------------------------------------------------------------------------

def _esc(s) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _named(name, url) -> str:
    """A Slack link when Vaundro knows its own address (BASE_URL), else the bold name."""
    name = _esc(name) or "(untitled)"
    return f"<{url}|{name}>" if url else f"*{name}*"


def message(payload: dict) -> dict:
    """Slack's ``{"text": ...}`` for one queued event (the same payload a webhook gets)."""
    kind, data = payload.get("type"), payload.get("data") or {}
    p = data.get("project") or {}
    where = f" in {_named(p.get('name'), p.get('url'))}" if p else ""
    if kind == "interview.added":
        i = data["interview"]
        text = f"New interview{where}: {_named(i.get('title'), i.get('url'))}"
    elif kind in ("highlight.tagged", "automation.urgent"):
        h, tag = data["highlight"], data["tag"]
        lead = "Urgent highlight" if kind == "automation.urgent" else "Highlight tagged"
        text = f"{lead} *{_esc(tag.get('name'))}*{where}: {_named('Open the highlight', h.get('url'))}"
        if h.get("text"):
            text += "\n>" + _esc(" ".join(h["text"].split())[:500])
    elif kind == "report.published":
        r = data["report"]
        text = f"Report published{where}: {_named(r.get('title'), r.get('url'))}"
    elif kind == "automation.review":
        tag = data["tag"]
        text = (f"{data.get('interviews')} interviews{where} now share the tag *{_esc(tag.get('name'))}*. "
                "Time to review the theme.")
    else:
        text = "Vaundro is connected to this channel. You'll see the events you picked here."
    return {"text": text}


def post(url: str, msg: dict) -> tuple[int | None, str | None]:
    return webhooks.request(url, json.dumps(msg, ensure_ascii=False).encode())


def _sender():
    """The function that posts to Slack; tests replace it."""
    return post


def send(ep: WebhookEndpoint, payload: dict) -> tuple[int | None, str | None]:
    """Called by webhooks.send_one for a 'slack' row. Raises KeyStoreError when the address can't be read."""
    from app.ai.keys import decrypt_secret
    return _sender()(decrypt_secret(ep.secret_enc, PURPOSE), message(payload))
