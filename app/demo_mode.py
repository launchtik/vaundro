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
- No IP addresses are written to the audit and access logs, and none to the server's log:
  ``hide_visitors_in_server_log`` drops the address and the query string (search words)
  from uvicorn's access log lines, whatever command starts the server.
"""
from __future__ import annotations

import ipaddress
import json
import logging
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
    ("POST", r"/account/password"), ("POST", r"/account/tokens(/.*)?"), ("POST", r"/account/delete"), ("POST", r"/account/2fa(/.*)?"),
    ("POST", r"/w/[^/]+/members/.*"), ("POST", r"/w/[^/]+/invites/.*"),
    ("POST", r"/w/[^/]+/ai-settings"), ("POST", r"/w/[^/]+/ask"), ("POST", r"/w/[^/]+/evidence"), ("POST", r"/w/[^/]+/settings/.*"), ("POST", r"/w/[^/]+/delete"), ("POST", r"/w/[^/]+/import"), ("POST", r"/w/[^/]+/exports(/.*)?"), ("POST", r"/w/[^/]+/sample-project"),
    ("POST", r"/w/[^/]+/webhooks(/.*)?"), ("POST", r"/w/[^/]+/integrations(/.*)?"),
    ("POST", r"/p/[^/]+/r/[^/]+/notion"), ("*", r"/p/[^/]+/drive"), ("*", r"/integrations/google/.*"), ("POST", r"/w/[^/]+/tag-suggestions"), ("POST", r"/w/[^/]+/meaning-search"),
    ("POST", r"/p/[^/]+/r/[^/]+/share"), ("*", r"/s/.*"),
    ("POST", r"/p/[^/]+/transcripts/(paste|upload)"), ("POST", r"/p/[^/]+/import"), ("POST", r"/p/[^/]+/recordings"),
    ("POST", r"/p/[^/]+/imports/.*"),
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
        if task.startswith("TASK: tag suggestions"):
            raise AIError("The demo has no prepared tag suggestions. On your own copy, the AI suggests tags on your "
                          "own key.", 400)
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
        items = _items(prompt, "P")
        # Only the questions of the sample project whose interviews are in this prompt (found by its quotes,
        # so it still works after a visitor renames an interview).
        scripts = [qa for s in self.specs if (qs := s.get("ai", {}).get("questions", []))
                   and _find(items, qs[0]["citations"][0]["quote"]) for qa in qs]
        script = match_question(q, scripts)
        if script is None:
            raise DemoNoAnswer()
        cites = []
        for c in script["citations"]:
            it = _find(items, c["quote"], c.get("transcript"))
            cites.append({"passage_id": it.id if it else "", "quote": c["quote"]})
        return {"answer": script["answer"], "citations": cites}


class DemoNoAnswer(AIError):
    """A question the demo has no prepared answer for (the web page then suggests the closest ones)."""

    def __init__(self):
        super().__init__("The demo has prepared answers for the questions above only, and sends nothing to a model. "
                         "On your own copy, any question goes to the AI you choose.", 400)


# Words that say nothing about what a question is about, and words that mean the same here.
_STOP = set("a an the of to in on for and or is are was were be been do does did would could should will can "
            "have has had what which who why how when where about with if they them their people customers "
            "customer users user person larder we our you your it this that there any most more much".split())
_SAME = {"cancelled": "cancel", "canceled": "cancel", "cancelling": "cancel", "canceling": "cancel",
         "cancellation": "cancel", "cancellations": "cancel", "leave": "cancel", "left": "cancel", "quit": "cancel",
         "stop": "cancel", "stopped": "cancel", "churn": "cancel", "churned": "cancel", "leaving": "cancel",
         "paused": "pause", "pausing": "pause", "skip": "pause", "skipping": "pause", "skipped": "pause",
         "price": "price", "prices": "price", "pricing": "price", "cost": "price", "costs": "price",
         "expensive": "price", "money": "price", "switch": "switch", "switched": "switch", "competitor": "switch",
         "competitors": "switch", "rival": "switch", "rivals": "switch", "miss": "miss", "missed": "miss",
         "like": "miss", "liked": "miss", "back": "back", "return": "back", "fix": "fix", "improve": "fix",
         "problems": "problem", "issues": "problem", "issue": "problem", "complaints": "problem",
         "complain": "problem", "reasons": "reason"}


def _words(text: str) -> frozenset[str]:
    return frozenset(_SAME.get(w, w) for w in _norm(text).split() if w not in _STOP)


def match_question(question: str, scripts: list[dict]) -> dict | None:
    """The prepared answer for a question: the same words as a sample question or one of its other
    wordings ("also" in project.json), ignoring case, punctuation and filler words."""
    asked = _norm(question)
    for qa in scripts:
        if any(_norm(x) == asked for x in [qa["question"], *qa.get("also", [])]):
            return qa
    key = _words(question)
    if not key:
        return None
    for qa in scripts:
        if any(_words(x) == key for x in [qa["question"], *qa.get("also", [])]):
            return qa
    return None


def suggest(question: str, project_name: str, n: int = 3) -> list[int]:
    """Indexes of the sample questions closest to an unanswered one, best first (at most n)."""
    key = _words(question)
    scored = []
    for i, qa in enumerate(questions(project_name)):
        best = max(len(key & _words(x)) for x in [qa["question"], *qa.get("also", [])])
        if best:
            scored.append((-best, i))
    return [i for _, i in sorted(scored)[:n]]


def questions(project_name: str) -> list[dict]:
    for _, spec in _load_projects():
        if spec["name"] == project_name:
            return spec.get("ai", {}).get("questions", [])
    return []


def sample_questions(project_name: str) -> list[str]:
    return [qa["question"] for qa in questions(project_name)]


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
    # Only questions marked "preload" are answered up front; the rest wait as buttons on the AI page.
    for qa in reversed([qa for qa in ai.get("questions", []) if qa.get("preload")]):  # newest first = first in file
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


def _limit_key(ip: str) -> str:
    """One allowance per IPv4 address, and per /64 for IPv6, since one home or server
    usually holds a whole /64 and could otherwise pick a new address for every start."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 6:
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def _wide_key(ip: str) -> str | None:
    """The /48 around an IPv6 address, counted as well as its /64."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if addr.version == 6 and addr.ipv4_mapped is None:
        return "wide:" + str(ipaddress.ip_network(f"{addr}/48", strict=False))
    return None


class StartLimiter:
    """At most DEMO_STARTS_PER_HOUR new demos per IP address (per /64 for IPv6), and at most
    DEMO_STARTS_PER_MINUTE from everyone together, so nobody can fill DEMO_MAX_ACTIVE in
    one burst. Kept in memory only."""

    def __init__(self):
        self._lock = threading.Lock()
        self._starts: dict[str, deque] = {}
        self._recent: deque = deque()

    def allow(self, ip: str) -> bool:
        s = get_settings()
        t = time.monotonic()
        key = _limit_key(ip)
        with self._lock:
            while self._recent and t - self._recent[0] > 60:
                self._recent.popleft()
            if len(self._recent) >= s.demo_starts_per_minute:
                return False
            checks = [(key, s.demo_starts_per_hour)]
            if wide := _wide_key(ip):  # a home or server can hold a /56 or /48: 256 or more /64s to rotate through
                checks.append((wide, 4 * s.demo_starts_per_hour))
            queues = []
            for k, limit in checks:
                q = self._starts.setdefault(k, deque())
                while q and t - q[0] > 3600:
                    q.popleft()
                if len(q) >= limit:
                    return False
                queues.append(q)
            for q in queues:
                q.append(t)
            self._recent.append(t)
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
                from app import usage
                usage.prune(db)
                db.commit()
        except Exception:  # keep the thread alive; the next round tries again
            pass
        _stop.wait(600)


class _NoVisitorDetails(logging.Filter):
    """uvicorn's access line is '%s - "%s %s HTTP/%s" %d' with (client, method, path?query, version,
    status). Keep the method, path and status; drop the client address and the query string. A line
    in any other shape (a future uvicorn) is dropped rather than risk writing an address."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not (isinstance(args, tuple) and len(args) == 5):
            return False
        _client, method, path, version, status = args
        record.args = ("-", method, str(path).split("?", 1)[0], version, status)
        return True


def hide_visitors_in_server_log() -> None:
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _NoVisitorDetails) for f in access.filters):
        access.addFilter(_NoVisitorDetails())


def start_background() -> None:
    global _thread
    if not enabled():
        return
    hide_visitors_in_server_log()  # main.lifespan calls this after uvicorn has set up its logging
    if _thread is not None:
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="demo-cleanup", daemon=True)
    _thread.start()


def stop_background() -> None:
    global _thread
    _stop.set()
    _thread = None
