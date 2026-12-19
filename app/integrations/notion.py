"""Notion export (master plan step 71c): "Export to Notion" on a report makes a Notion page with its findings and quotes.

An owner saves a Notion internal-integration token and the parent page the exports go under
(``integration_settings`` row, service 'notion'). The token is encrypted with SECRET_KEY like AI keys and never shown
again; only its last four characters are. The page is built from the report's Markdown (app/report_md.py), so it has
the same order and content as the download. Only api.notion.com is ever called, and tests replace ``_sender``.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app import audit, report_md, reports
from app.ai.keys import KeyStoreError, decrypt_secret, encrypt_secret, key_hint
from app.models import IntegrationSetting, Project, Report, User, Workspace

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
PURPOSE = b"vaundro-notion-token:"
TEXT_MAX = 2000      # Notion's limit for one rich-text piece
BLOCKS_PER_CALL = 100
MAX_BLOCKS = 1000    # shortcut: a longer report is cut with a note; split into several pages if anyone needs more
_PAGE_ID = re.compile(r"([0-9a-f]{32})(?:[?#].*)?$")


class NotionError(Exception):
    pass


def page_id(text: str) -> str:
    """A Notion page id from the id itself (with or without dashes) or the page's address."""
    m = _PAGE_ID.search(text.strip().lower().replace("-", ""))
    if not m:
        raise NotionError("Paste the parent page's address or its 32-character id.")
    h = m.group(1)
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def setting(db: Session, ws: Workspace) -> IntegrationSetting | None:
    return db.get(IntegrationSetting, (ws.id, "notion"))


def save(db: Session, ws: Workspace, token: str, parent: str, user: User, request=None) -> None:
    """Save (or replace) the token and parent page. The caller commits."""
    token = token.strip()
    if not (20 <= len(token) <= 200) or any(c.isspace() for c in token):
        raise NotionError("That doesn't look like a Notion integration token.")
    pid = page_id(parent)
    row = setting(db, ws) or IntegrationSetting(workspace_id=ws.id, service="notion")
    try:
        row.secret_enc, row.key_hint = encrypt_secret(token, PURPOSE), key_hint(token)
    except KeyStoreError as e:
        raise NotionError(str(e))
    row.settings, row.set_by, row.updated_at = {"parent_page_id": pid}, user.id, datetime.now(timezone.utc)
    db.add(row)
    audit.record(db, "integration.notion_saved", request=request, actor=user, workspace_id=ws.id, target=row.key_hint)


def remove(db: Session, ws: Workspace, user: User, request=None) -> None:
    if (row := setting(db, ws)) is not None:
        db.delete(row)
        audit.record(db, "integration.notion_removed", request=request, actor=user, workspace_id=ws.id)


def _rich(text: str) -> list[dict]:
    """Rich text with **bold**, *italic* and [label](link) kept, cut into Notion's 2000-character pieces."""
    out = []
    for part in re.split(r"(\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\([^)]+\))", text):
        if not part:
            continue
        ann, link = {}, None
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            part, ann = part[2:-2], {"bold": True}
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            part, ann = part[1:-1], {"italic": True}
        elif m := re.fullmatch(r"\[([^\]]+)\]\(([^)]+)\)", part):
            part, link = m.group(1), m.group(2) if m.group(2).startswith("https://") else None
        for i in range(0, len(part), TEXT_MAX):
            piece = {"type": "text", "text": {"content": part[i:i + TEXT_MAX]}}
            if link:
                piece["text"]["link"] = {"url": link}
            if ann:
                piece["annotations"] = ann
            out.append(piece)
    return out


def _block(kind: str, text: str) -> dict:
    return {"object": "block", "type": kind, kind: {"rich_text": _rich(text)}}


def blocks(markdown: str) -> list[dict]:
    """The report's Markdown as Notion blocks: headings, paragraphs, quotes, list items; table rows as paragraphs."""
    out, quote = [], []
    lines = markdown.splitlines()[1:]  # the title is the page's title

    def end_quote():
        if quote:
            out.append(_block("quote", "\n".join(quote).strip()))
            quote.clear()

    for line in lines:
        if line.startswith(">"):
            quote.append(line[1:].removeprefix(" "))
            continue
        end_quote()
        if not line.strip() or re.fullmatch(r"\|[\s\-:|]+\|", line):
            continue
        if m := re.match(r"(#{1,3}) (.*)", line):
            out.append(_block(f"heading_{len(m.group(1))}", m.group(2)))
        elif line.startswith("- "):
            out.append(_block("bulleted_list_item", line[2:]))
        elif line.startswith("|"):
            out.append(_block("paragraph", " · ".join(c.strip() for c in line.strip("|").split(" | "))))
        else:
            out.append(_block("paragraph", line))
    end_quote()
    if len(out) > MAX_BLOCKS:
        out = out[:MAX_BLOCKS - 1] + [_block("paragraph", "The report is longer than this. See the rest in Vaundro.")]
    return out


def _send(method: str, path: str, token: str, body: dict) -> tuple[int, dict]:
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(), method=method, headers={
        "Authorization": f"Bearer {token}", "Notion-Version": VERSION, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read(1_000_000) or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read(100_000) or b"{}")
        except ValueError:
            return e.code, {}
    except (OSError, ValueError) as e:
        raise NotionError(f"Couldn't reach Notion ({type(e).__name__}).")


def _sender():
    return _send


def _call(method: str, path: str, token: str, body: dict) -> dict:
    status, data = _sender()(method, path, token, body)
    if 200 <= status < 300:
        return data
    if status == 401:
        raise NotionError("Notion didn't accept the token. Save it again on the Integrations page.")
    if status == 404:
        raise NotionError("Notion can't find the parent page. In Notion, share that page with your integration "
                          "(••• → Connections).")
    raise NotionError(f"Notion answered {status}: {str(data.get('message', ''))[:200]}")


def export(db: Session, ws: Workspace, p: Project, r: Report, user: User, base_url: str, request=None) -> str:
    """Make the Notion page; returns its address. The caller commits (the audit record)."""
    from app import report_review
    if why := report_review.blocked(db, ws, r):  # a Notion page is a copy outside Vaundro, like a share
        raise NotionError(why)
    row = setting(db, ws)
    if row is None:
        raise NotionError("Connect Notion on the Integrations page first.")
    try:
        token = decrypt_secret(row.secret_enc, PURPOSE)
    except KeyStoreError as e:
        raise NotionError(str(e))
    all_blocks = blocks(report_md.render(reports.view(db, p, r), p.name, base_url))
    page = _call("POST", "/pages", token, {
        "parent": {"page_id": row.settings["parent_page_id"]},
        "properties": {"title": {"title": _rich(r.title)}},
        "children": all_blocks[:BLOCKS_PER_CALL]})
    for i in range(BLOCKS_PER_CALL, len(all_blocks), BLOCKS_PER_CALL):
        _call("PATCH", f"/blocks/{page['id']}/children", token, {"children": all_blocks[i:i + BLOCKS_PER_CALL]})
    audit.record(db, "integration.notion_export", request=request, actor=user, workspace_id=ws.id, target=r.title)
    return str(page.get("url") or "")
