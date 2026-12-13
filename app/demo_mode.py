"""Public demo: every visitor gets their own copy of a sample workspace, deleted after a while.

Turned on with DEMO_MODE=true. Meant for a separate instance with its own database
(for example demo.vaundro.com), never for an instance with real data:

- The log-in page becomes a "Start the demo" button. Pressing it creates a throwaway
  account (no email, no password) that owns a fresh copy of the sample workspace in
  ``examples/demo-workspace/``, and signs the visitor in.
- Each copy is deleted DEMO_TTL_HOURS after it was made (a background thread checks
  every 10 minutes), so nothing a visitor types stays for long and nobody sees
  anybody else's changes.
- Visitors can read, highlight, tag, write notes, search, delete and export. They
  cannot upload or paste transcripts, import files, invite people, make API tokens,
  set passwords or save an AI key (see BLOCKED).
- AI never calls a provider. ``ScriptedProvider`` answers from the prepared results in
  each ``project.json`` (themes, summaries, a few questions), so no API key is needed
  or used, whatever keys the server has.
- No IP addresses are written to the audit and access logs.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import auth, deletion, services
from app.ai import analysis
from app.ai.providers import AIError
from app.config import get_settings
from app.importers.dovetail_csv import import_dovetail_csv
from app.importers.transcripts import SUPPORTED_EXTENSIONS
from app.models import Project, User, Workspace
from app.textmatch import find_span

DEMO_DIR = Path(__file__).resolve().parent.parent / "examples" / "demo-workspace"
EMAIL_DOMAIN = "demo.invalid"  # .invalid can never be a real address (RFC 2606)
WORKSPACE_NAME = "Demo workspace"


def enabled() -> bool:
    return get_settings().demo_mode


# --- what visitors cannot do --------------------------------------------------------------

# (method, path pattern). Matched against the whole path.
BLOCKED: list[tuple[str, re.Pattern]] = [(m, re.compile(p)) for m, p in [
    ("*", r"/setup"), ("*", r"/signup"), ("POST", r"/login"), ("*", r"/invite/.*"),
    ("POST", r"/workspaces"),
    ("POST", r"/account/password"), ("POST", r"/account/tokens(/.*)?"), ("POST", r"/account/delete"),
    ("POST", r"/w/[^/]+/members/.*"), ("POST", r"/w/[^/]+/invites/.*"),
    ("POST", r"/w/[^/]+/ai-settings"), ("POST", r"/w/[^/]+/delete"),
    ("POST", r"/p/[^/]+/transcripts/(paste|upload)"), ("POST", r"/p/[^/]+/import"), ("POST", r"/p/[^/]+/recordings"),
]]
BLOCKED_MESSAGE = "That isn't available in the demo. On your own copy of Vaundro it works."


def blocked(method: str, path: str) -> bool:
    if path.startswith("/api/"):
        # The API only reads in the demo (the web pages do the writing); no tokens can be made anyway.
        return method not in ("GET", "HEAD", "OPTIONS")
    return any(m in ("*", method) and p.fullmatch(path) for m, p in BLOCKED)


# --- prepared AI answers ------------------------------------------------------------------

def _load_projects() -> list[tuple[Path, dict]]:
    out = []
    for f in sorted(DEMO_DIR.glob("*/project.json")):
        spec = json.loads(f.read_text(encoding="utf-8"))
        folder = (f.parent / spec["folder"]).resolve() if spec.get("folder") else f.parent
        out.append((folder, spec))
    return out


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", s.lower()).split())


@dataclass
class _PromptItem:
    id: str
    group: str  # interview label for passages, header for highlights
    text: str


def _items(prompt: str, prefix: str) -> list[_PromptItem]:
    """Numbered items in an analysis prompt, with the interview each passage belongs to."""
    out: list[_PromptItem] = []
    group = ""
    current: _PromptItem | None = None
    for line in prompt.split("\n"):
        if line.startswith("## Interview: "):
            group = line[len("## Interview: "):]
            current = None
            continue
        m = re.match(rf"^\[({prefix}\d+)\](.*)$", line)
        if m:
            current = _PromptItem(m.group(1), group or m.group(2), "")
            out.append(current)
        elif line.startswith("</"):
            current = None
        elif current is not None:
            current.text += ("\n" if current.text else "") + line
    return out


def _find(items: list[_PromptItem], quote: str, group: str | None = None) -> _PromptItem | None:
    for it in items:
        if (group is None or it.group.split(" | ")[0] == group) and find_span(it.text, quote):
            return it
    return None


@dataclass
class ScriptedProvider:
    """Answers analysis prompts from the prepared results in examples/demo-workspace/*/project.json.

    Never calls a model. Anything without a prepared answer gets a clear message instead.
    """
    model: str = "prepared demo results"
    name: str = "demo"
    specs: list[dict] = field(default_factory=lambda: [s for _, s in _load_projects()])

    def generate_json(self, *, system: str, prompt: str, schema: dict, max_tokens: int = 16000) -> dict:
        task = prompt.split("\n", 1)[0]
        if task.startswith("TASK: themes"):
            return self._themes(task, prompt)
        if task.startswith("TASK: summary"):
            return self._summary(prompt)
        if task.startswith("TASK: answer"):
            return self._answer(prompt)
        raise AIError("The demo has no prepared answer for this.", 400)

    def _themes(self, task: str, prompt: str) -> dict:
        spec = next((s for s in self.specs if repr(s["name"]) in task and s.get("ai", {}).get("themes")), None)
        if spec is None:
            raise AIError("The demo only has prepared themes for its sample projects. On your own copy, themes "
                          "come from your AI key.", 400)
        items = _items(prompt, "H")
        themes = []
        for th in spec["ai"]["themes"]:
            ids = [it.id for q in th["quotes"] if (it := _find(items, q))]
            if ids:
                themes.append({"name": th["name"], "description": th["description"], "highlight_ids": ids})
        return {"themes": themes}

    def _summary(self, prompt: str) -> dict:
        label = prompt.split("\n", 1)[0].split("(", 1)[-1].rsplit(")", 1)[0]
        title = label.split(" | ")[0]
        script = next((s["ai"]["summaries"][title] for s in self.specs if title in s.get("ai", {}).get("summaries", {})),
                      None)
        if script is None:
            raise AIError("The demo only has prepared summaries for the interviews in 'Why customers cancel'. "
                          "On your own copy, summaries come from your AI key.", 400)
        items = _items(prompt, "P")
        points = []
        for kp in script["key_points"]:
            it = _find(items, kp["quote"])
            points.append({"point": kp["point"], "passage_id": it.id if it else "", "quote": kp["quote"]})
        return {"summary": script["summary"], "key_points": points}

    def _answer(self, prompt: str) -> dict:
        q = re.search(r"^QUESTION: (.*)$", prompt, re.M).group(1)
        script = next((qa for s in self.specs for qa in s.get("ai", {}).get("questions", [])
                       if _norm(qa["question"]) == _norm(q)), None)
        if script is None:
            raise AIError("The demo can only answer its sample questions (listed under the question box). "
                          "On your own copy, any question goes to your AI key.", 400)
        items = _items(prompt, "P")
        cites = []
        for c in script["citations"]:
            it = _find(items, c["quote"], c.get("transcript"))
            cites.append({"passage_id": it.id if it else "", "quote": c["quote"]})
        return {"answer": script["answer"], "citations": cites}


def sample_questions(project_name: str) -> list[str]:
    for _, spec in _load_projects():
        if spec["name"] == project_name:
            return [qa["question"] for qa in spec.get("ai", {}).get("questions", [])]
    return []


# --- making and removing sandboxes ---------------------------------------------------------

def is_demo_user(user: User | None) -> bool:
    return user is not None and user.email.endswith("@" + EMAIL_DOMAIN)


def _load_project(db: Session, ws: Workspace, folder: Path, spec: dict, provider: ScriptedProvider) -> Project:
    project = Project(workspace_id=ws.id, name=spec["name"], description=spec.get("description"))
    db.add(project)
    db.commit()
    meta = spec.get("transcripts", {})
    for f in sorted(folder.iterdir()):
        # .csv is the Dovetail highlights file and .json the project spec, both loaded separately.
        if f.suffix.lower() not in SUPPORTED_EXTENSIONS or f.suffix.lower() in (".csv", ".json") \
                or f.name.lower() == "readme.md":
            continue
        m = meta.get(f.name, {})
        t, _ = services.transcript_from_upload(db, project, f.name, f.read_bytes(), title=m.get("title"),
                                               participant=m.get("participant"))
        if m.get("date"):
            t.interview_date = date.fromisoformat(m["date"])
            db.commit()
    for f in sorted(folder.glob("*.csv")):
        import_dovetail_csv(db, project, f.read_bytes())
    ai = spec.get("ai", {})
    if ai.get("themes"):
        analysis.themes(db, project, provider)
    if ai.get("summaries"):
        for t in sorted(project_transcripts(db, project), key=lambda t: t.title):
            if t.title in ai["summaries"]:
                analysis.summarize(db, t, provider)
    for qa in reversed(ai.get("questions", [])):  # newest first on the page = first in the file
        analysis.ask(db, project, qa["question"], provider)
    return project


def project_transcripts(db: Session, project: Project):
    from app.models import Transcript
    return db.scalars(select(Transcript).where(Transcript.project_id == project.id)).all()


def create_sandbox(db: Session) -> tuple[User, Workspace, Project]:
    """A throwaway account that owns a fresh copy of the sample workspace. Returns its first project."""
    tag = secrets.token_hex(5)
    user = User(email=f"visitor-{tag}@{EMAIL_DOMAIN}", name="Demo visitor", password_hash=None)
    db.add(user)
    ws = Workspace(name=WORKSPACE_NAME, slug=f"demo-{tag}")
    db.add(ws)
    db.flush()
    auth.add_member(db, ws.id, user.id, "owner")
    db.commit()
    provider = ScriptedProvider()
    projects = [_load_project(db, ws, folder, spec, provider) for folder, spec in _load_projects()]
    return user, ws, projects[0]


def expired_users(db: Session, ttl: timedelta | None = None) -> list[User]:
    ttl = ttl if ttl is not None else timedelta(hours=get_settings().demo_ttl_hours)
    return list(db.scalars(select(User).where(User.email.like(f"%@{EMAIL_DOMAIN}"),
                                              User.created_at < func.now() - ttl)).all())


def cleanup(db: Session, ttl: timedelta | None = None) -> int:
    """Delete demo accounts (and their workspaces) older than the TTL. Returns how many went."""
    n = 0
    for user in expired_users(db, ttl):
        try:
            deletion.delete_account(db, user)
            db.commit()
            n += 1
        except ValueError:  # cannot happen for demo accounts (nobody else joins), but never stop the loop
            db.rollback()
    return n


def active_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.email.like(f"%@{EMAIL_DOMAIN}"))) or 0


class StartLimiter:
    """At most DEMO_STARTS_PER_HOUR new demos per IP address, kept in memory only."""

    def __init__(self):
        self._lock = threading.Lock()
        self._starts: dict[str, deque] = {}

    def allow(self, ip: str) -> bool:
        limit = get_settings().demo_starts_per_hour
        t = time.monotonic()
        with self._lock:
            q = self._starts.setdefault(ip, deque())
            while q and t - q[0] > 3600:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(t)
            if len(self._starts) > 10_000:  # forget idle addresses
                for k in [k for k, v in self._starts.items() if not v or t - v[-1] > 3600]:
                    del self._starts[k]
            return True


limiter = StartLimiter()


# --- background cleanup -------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop():
    from app.db import SessionLocal
    while not _stop.is_set():
        try:
            with SessionLocal() as db:
                cleanup(db)
        except Exception:  # keep the thread alive; the next round tries again
            pass
        _stop.wait(600)


def start_background() -> None:
    global _thread
    if not enabled() or _thread is not None:
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="demo-cleanup", daemon=True)
    _thread.start()


def stop_background() -> None:
    global _thread
    _stop.set()
    _thread = None
