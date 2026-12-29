"""Load a workspace export (app/export.py) back in: from hosted to self-hosted, back again, or to another server.

Rules (docs/export-import.md):

- An export goes into an existing workspace that is still empty, so nothing is ever overwritten or merged. The
  person importing must be an owner of it, and the workspace must be writable on its plan.
- The whole file is read and checked before anything is written: the format version, the checksums in
  manifest.json, every field, and every reference between items. Then everything is written in one transaction;
  any failure writes nothing.
- Ids are kept where this server doesn't use them yet, so links and API clients keep working after a move; any id
  already taken is replaced, and every reference to it (inside saved AI results and saved searches too) follows.
- People: the importer is already an owner. Other members are added only when the owner asks, and only if an
  account with a confirmed email exists on this server; on a hosted plan with no room for another editor they
  join as viewers with their role paused, as on a plan change. A private project stays private: only the members
  added here get it back. Comments by people without an account here keep the writer's name.
- No secrets come in, because none go out: AI keys, passwords, two-factor secrets, tokens and invites. The AI
  provider, model and server are restored when the workspace has no AI settings yet; the key must be entered again.
"""
import hashlib
import io
import json
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, auth, billing, workspace_rules
from app.models import (AIInstructions, AIQuestionTemplate, AIResult, Collection, CollectionItem, Comment,
                        CommentMention, CrossAnswer, CustomRole, Decision, DecisionEvent, DecisionEvidence, DecisionLink,
                        EvidenceCheck, Highlight, HighlightTag, Project, ProjectMember, ProjectRole, Report, ReportFinding,
                        ReportQuote, ReportTemplate, SavedSearch, Tag, Transcript, User, Workspace,
                        WorkspaceAISettings, WorkspaceMember)

SUPPORTED = (1, 2)
MAX_FILES = 100_000
MAX_UNPACKED = 2 * 1024 ** 3  # a zip that would unpack to more than this is refused
MAX_JSON = 512 * 1024 ** 2    # one JSON file
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
STANCES = ("supports", "contradicts")
STATUSES = ("proposed", "decided", "implemented", "revisited")
EVENTS = ("created", "status", "owner")
KINDS = ("themes", "summary", "answer")
ROLES = ("owner", "editor", "viewer")
TARGET_KINDS = {"highlight": "highlight_id", "transcript": "transcript_id", "report": "report_id",
                "decision": "decision_id"}


class ImportProblem(Exception):
    """The file can't be imported; nothing was written. ``message`` says why in plain words."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass
class Result:
    """What an import did, or (dry run) would do."""
    format_version: int
    source_name: str
    counts: dict[str, int] = field(default_factory=dict)
    members_added: list[str] = field(default_factory=list)        # "email (role)"
    members_paused: list[str] = field(default_factory=list)       # joined as viewers, role paused by the plan
    members_not_here: list[str] = field(default_factory=list)     # no account with a checked address here
    members_skipped: list[str] = field(default_factory=list)      # owner chose not to add members
    members_outside: list[str] = field(default_factory=list)      # address outside the workspace's email domains
    notes: list[str] = field(default_factory=list)
    ids_replaced: int = 0
    written: bool = False


def read_upload(file) -> bytes:
    """The uploaded zip's bytes, refusing more than IMPORT_MAX_MB (read in pieces, never all at once first)."""
    from app.config import get_settings
    limit = get_settings().import_max_mb * 1024 * 1024
    out = bytearray()
    while piece := file.file.read(1024 * 1024):
        out += piece
        if len(out) > limit:
            raise ImportProblem(f"The file is larger than {get_settings().import_max_mb} MB, the most this server "
                                "accepts (IMPORT_MAX_MB). Nothing was imported.")
    if not out:
        raise ImportProblem("Choose the export's .zip file first.")
    return bytes(out)


# --- reading and checking the file ---------------------------------------------------------------------------

def _bad(where: str, what: str) -> ImportProblem:
    return ImportProblem(f"{where}: {what}. Nothing was imported.")


class _Check:
    """Field readers that raise ImportProblem with the place in the file."""

    def __init__(self, where: str):
        self.where = where

    def at(self, sub: str) -> "_Check":
        return _Check(f"{self.where}, {sub}")

    def obj(self, v, what="an object") -> dict:
        if not isinstance(v, dict):
            raise _bad(self.where, f"expected {what}")
        return v

    def list(self, d: dict, key: str) -> list:
        v = d.get(key, [])
        if v is None:
            return []
        if not isinstance(v, list):
            raise _bad(self.where, f"{key} should be a list")
        return v

    def text(self, d: dict, key: str, max_len: int, required=False, empty_ok=True) -> str | None:
        v = d.get(key)
        if v is None:
            if required:
                raise _bad(self.where, f"{key} is missing")
            return None
        if not isinstance(v, str):
            raise _bad(self.where, f"{key} should be text")
        if len(v) > max_len:
            raise _bad(self.where, f"{key} is longer than {max_len} characters")
        if not empty_ok and not v.strip():
            raise _bad(self.where, f"{key} is empty")
        return v

    def int(self, d: dict, key: str, lo=0, hi=2**31 - 1) -> int | None:
        v = d.get(key)
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise _bad(self.where, f"{key} should be a whole number from {lo} to {hi}")
        return v

    def bool(self, d: dict, key: str) -> bool:
        v = d.get(key, False)
        if not isinstance(v, bool):
            raise _bad(self.where, f"{key} should be true or false")
        return v

    def id(self, d: dict, key: str, required=False) -> str | None:
        v = d.get(key)
        if v is None:
            if required:
                raise _bad(self.where, f"{key} is missing")
            return None
        try:
            return str(uuid.UUID(str(v)))
        except ValueError:
            raise _bad(self.where, f"{key} isn't a valid id")

    def when(self, d: dict, key: str) -> datetime | None:
        v = d.get(key)
        if v is None:
            return None
        try:
            out = datetime.fromisoformat(str(v))
        except ValueError:
            raise _bad(self.where, f"{key} isn't a valid date and time")
        if out.tzinfo is None:
            raise _bad(self.where, f"{key} has no time zone")
        return out

    def day(self, d: dict, key: str) -> date | None:
        v = d.get(key)
        if v is None:
            return None
        try:
            return date.fromisoformat(str(v))
        except ValueError:
            raise _bad(self.where, f"{key} isn't a valid date")

    def choice(self, d: dict, key: str, options, default=None) -> str:
        v = d.get(key, default)
        if v not in options:
            raise _bad(self.where, f"{key} should be one of {', '.join(options)}")
        return v

    def email(self, d: dict, key: str) -> str | None:
        v = self.text(d, key, 320)
        return v.strip().lower() if v and "@" in v else None


def _json(z: zipfile.ZipFile, name: str):
    info = z.getinfo(name)
    if info.file_size > MAX_JSON:
        raise ImportProblem(f"{name} is too large to import. Nothing was imported.")
    try:
        return json.loads(z.read(name).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ImportProblem(f"{name} isn't valid JSON. Nothing was imported.")


def read_export(data: bytes) -> dict:
    """Open the zip and check it is a whole, unchanged Vaundro export. Returns workspace.json with each project's
    project.json under ``projects[i]["data"]``. Raises ImportProblem."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, ValueError, OSError):
        raise ImportProblem("This isn't a zip file. Choose the .zip that Workspace settings, Download export gave you.")
    if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
        raise ImportProblem("This zip is too large to import here. Nothing was imported.")
    names = {i.filename for i in infos}
    if "workspace.json" not in names:
        raise ImportProblem("This zip isn't a Vaundro workspace export: it has no workspace.json. Nothing was imported.")
    try:
        ws = _json(z, "workspace.json")
        version = ws.get("format_version") if isinstance(ws, dict) else None
        if not isinstance(version, int) or isinstance(version, bool):
            raise ImportProblem("workspace.json has no format version, so this isn't a Vaundro export. Nothing was imported.")
        if version > max(SUPPORTED):
            raise ImportProblem(f"This export was made by a newer Vaundro (format {version}; this server reads up to "
                                f"{max(SUPPORTED)}). Update this server, then import again. Nothing was imported.")
        if version not in SUPPORTED:
            raise ImportProblem(f"Export format {version} isn't supported. Nothing was imported.")
        if version >= 2:
            if "manifest.json" not in names:
                raise ImportProblem("manifest.json is missing, so the export can't be checked. Nothing was imported.")
            man = _json(z, "manifest.json")
            files = man.get("files") if isinstance(man, dict) else None
            if not isinstance(files, dict) or man.get("format_version") != version:
                raise ImportProblem("manifest.json doesn't match this export. Nothing was imported.")
            for name, digest in files.items():
                if name not in names:
                    raise ImportProblem(f"{name} is missing from the zip. Nothing was imported.")
                if hashlib.sha256(z.read(name)).hexdigest() != digest:
                    raise ImportProblem(f"{name} was changed or damaged after the export was made (its checksum "
                                        "doesn't match). Nothing was imported.")
            extra = names - set(files) - {"manifest.json"} - {n for n in names if n.endswith("/")}
            if any(n == "workspace.json" or n.endswith("project.json") for n in extra):
                raise ImportProblem("The zip has files the manifest doesn't list. Nothing was imported.")
        c = _Check("workspace.json")
        c.obj(ws)
        for i, p in enumerate(c.list(ws, "projects")):
            pc = c.at(f"project {i + 1}")
            pc.obj(p)
            folder = pc.text(p, "folder", 300, required=True)
            name = f"{folder}/project.json"
            if name not in names:
                raise _bad(pc.where, f"{name} is missing")
            p["data"] = _json(z, name)
        return ws
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, RuntimeError, NotImplementedError):
        raise ImportProblem("The zip is damaged and can't be read. Nothing was imported.")


# --- turning the file into rows ------------------------------------------------------------------------------

@dataclass
class _Plan:
    """Everything to write, checked, with the export's own ids (remapped just before writing)."""
    version: int
    source_name: str
    members: list[dict]
    projects: list[dict] = field(default_factory=list)       # project rows (+ "people": emails)
    tags: list[dict] = field(default_factory=list)
    transcripts: list[dict] = field(default_factory=list)
    highlights: list[dict] = field(default_factory=list)     # + "tag_ids"
    ai_results: list[dict] = field(default_factory=list)
    reports: list[dict] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    quotes: list[dict] = field(default_factory=list)
    decisions: list[dict] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    links: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    comments: list[dict] = field(default_factory=list)       # + "mentions"
    cross: list[dict] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    searches: list[dict] = field(default_factory=list)
    collections: list[dict] = field(default_factory=list)    # + "highlight_ids"
    ai_instructions: str | None = None
    templates: list[dict] = field(default_factory=list)    # report templates
    question_templates: list[dict] = field(default_factory=list)
    custom_roles: list[dict] = field(default_factory=list)  # step 74
    ai_settings: dict | None = None
    notes: list[str] = field(default_factory=list)


def _plan(ws: dict) -> _Plan:
    c = _Check("workspace.json")
    version = ws["format_version"]
    src = c.obj(ws.get("workspace") or {}, "the workspace")
    plan = _Plan(version, c.text(src, "name", 200) or "the exported workspace", members=[])

    for i, m in enumerate(c.list(ws, "members")):
        mc = c.at(f"member {i + 1}")
        mc.obj(m)
        email = mc.email(m, "email")
        if not email:
            raise _bad(mc.where, "it has no valid email address")
        role = mc.choice(m, "role", ROLES)
        paused = m.get("paused_role")
        if paused is not None and paused not in ("owner", "editor"):
            raise _bad(mc.where, "paused_role should be owner or editor")
        custom = mc.text(m, "custom_role", 60) if role == "viewer" and paused is None else None
        plan.members.append({"email": email, "role": paused or role, "custom_role": custom})
    for i, r in enumerate(c.list(ws, "custom_roles")):  # step 74; exports before it have none
        rc = c.at(f"custom role {i + 1}")
        rc.obj(r)
        name = " ".join(rc.text(r, "name", 60, required=True, empty_ok=False).split())
        if name.lower() in ROLES or any(x["name"].lower() == name.lower() for x in plan.custom_roles):
            raise _bad(rc.where, f"the role name {name!r} is taken")
        plan.custom_roles.append({"name": name, "permissions": [k for k in auth.PERMISSIONS
                                                                if k in rc.list(r, "permissions")]})

    project_ids: set[str] = set()
    for i, p in enumerate(c.list(ws, "projects")):
        pc = _Check(f"{p.get('folder')}/project.json")
        d = pc.obj(p["data"])
        pid = pc.id(d, "id", required=True)
        if pid in project_ids:
            raise _bad(pc.where, "the same project appears twice")
        project_ids.add(pid)
        plan.projects.append({"id": pid, "name": pc.text(d, "name", 200, required=True, empty_ok=False),
                              "description": pc.text(d, "description", 100_000), "private": pc.bool(d, "private"),
                              "created_at": pc.when(d, "created_at"),
                              "people": [e.strip().lower() for e in pc.list(d, "members")
                                         if isinstance(e, str) and "@" in e],
                              "roles": [(r["email"].strip().lower(), r["role"]) for r in pc.list(d, "roles")
                                        if isinstance(r, dict) and isinstance(r.get("email"), str)
                                        and r.get("role") in ("viewer", "editor")]})

    tag_ids: dict[str, dict] = {}
    seen_names: set[tuple] = set()
    for i, t in enumerate(c.list(ws, "tags")):
        tc = c.at(f"tag {i + 1}")
        tc.obj(t)
        tid = tc.id(t, "id", required=True)
        proj = tc.id(t, "project_id")
        if proj is not None and proj not in project_ids:
            raise _bad(tc.where, "it belongs to a project that isn't in the export")
        name = tc.text(t, "name", 120, required=True, empty_ok=False)
        key = (proj, name.lower())
        if tid in tag_ids or key in seen_names:
            raise _bad(tc.where, f"the tag {name!r} appears twice")
        seen_names.add(key)
        color = tc.text(t, "color", 7)
        if color is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = None
        row = {"id": tid, "project_id": proj, "name": name, "color": color,
               "description": tc.text(t, "description", 10_000), "created_at": tc.when(t, "created_at")}
        tag_ids[tid] = row
        plan.tags.append(row)

    decision_ids: set[str] = set()
    for p in c.list(ws, "projects"):
        _plan_project(plan, _Check(f"{p.get('folder')}/project.json"), p["data"], tag_ids)
    decision_ids = {d["id"] for d in plan.decisions}

    for key, out in (("cross_project_answers", plan.cross), ("evidence_checks", plan.checks)):
        for i, r in enumerate(c.list(ws, key)):
            rc = c.at(f"{key} {i + 1}")
            rc.obj(r)
            ids = [rc.id({"x": x}, "x") for x in (r.get("project_ids") or []) if x is not None]
            kept = [x for x in ids if x in project_ids]
            if not kept:
                plan.notes.append(f"An AI {'answer' if key.startswith('cross') else 'evidence check'} whose projects "
                                  "aren't in the export was left out.")
                continue
            row = {"id": rc.id(r, "id", required=True), "project_ids": kept, "result": rc.obj(r.get("result"), "a result"),
                   "provider": rc.text(r, "provider", 100, required=True), "model": rc.text(r, "model", 200, required=True),
                   "created_at": rc.when(r, "created_at"), "asked_by": rc.email(r, "asked_by")}
            if key == "cross_project_answers":
                row["question"] = rc.text(r, "question", 20_000, required=True)
            else:
                row["claim"] = rc.text(r, "claim", 20_000, required=True)
                dec = rc.id(r, "decision_id")
                row["decision_id"] = dec if dec in decision_ids else None
            out.append(row)

    search_names: set[tuple] = set()
    for i, s in enumerate(c.list(ws, "saved_searches")):
        sc = c.at(f"saved search {i + 1}")
        sc.obj(s)
        owner = sc.email(s, "owner")
        name = sc.text(s, "name", 80, required=True, empty_ok=False)
        proj = sc.id(s, "project_id")
        if not owner or (owner, name.lower()) in search_names:
            continue
        search_names.add((owner, name.lower()))
        plan.searches.append({"id": sc.id(s, "id", required=True), "owner": owner, "name": name,
                              "project_id": proj if proj in project_ids else None,
                              "params": sc.obj(s.get("params") or {}, "search settings"),
                              "created_at": sc.when(s, "created_at"), "updated_at": sc.when(s, "updated_at")})

    for i, t in enumerate(c.list(ws, "report_templates")):
        tc = c.at(f"report template {i + 1}")
        tc.obj(t)
        proj = tc.id(t, "project_id")
        if proj is not None and proj not in project_ids:
            continue  # its project isn't in the export, so nobody here should see it
        sections = tc.obj(t.get("sections") or {}, "template sections")
        findings = t.get("findings") or []
        if not isinstance(findings, list) or not all(isinstance(f, dict) for f in findings):
            raise _bad(tc.where, "its findings aren't a list")
        plan.templates.append({
            "project_id": proj, "name": tc.text(t, "name", 120, required=True, empty_ok=False),
            "description": tc.text(t, "description", 500) or "",
            "sections": {k: str(v)[:20_000] for k, v in sections.items() if k in reports_sections()},
            "findings": [{"title": str(f.get("title") or "")[:300], "body": str(f.get("body") or "")[:10_000]}
                         for f in findings[:60] if str(f.get("title") or "").strip()],
            "created_at": tc.when(t, "created_at")})
    hl_ids = {h["id"] for h in plan.highlights}
    coll_names: set[str] = set()
    for i, col in enumerate(c.list(ws, "collections")):
        cc = c.at(f"collection {i + 1}")
        cc.obj(col)
        name = cc.text(col, "name", 120, required=True, empty_ok=False)
        if name.lower() in coll_names:
            continue
        coll_names.add(name.lower())
        hids = [cc.id({"x": x}, "x") for x in (col.get("highlight_ids") or []) if x is not None]
        plan.collections.append({"id": cc.id(col, "id", required=True), "name": name,
                                 "description": cc.text(col, "description", 2000),
                                 "created_by": cc.email(col, "created_by"), "created_at": cc.when(col, "created_at"),
                                 "updated_at": cc.when(col, "updated_at"),
                                 "highlight_ids": list(dict.fromkeys(h for h in hids if h in hl_ids))})
    if ws.get("ai_instructions") is not None:
        plan.ai_instructions = c.text(ws, "ai_instructions", 2000) or None
    seen_q: set[str] = set()
    for i, t in enumerate(c.list(ws, "question_templates")):
        tc = c.at(f"question template {i + 1}")
        tc.obj(t)
        q = " ".join((tc.text(t, "question", 500, required=True, empty_ok=False) or "").split())
        if q.lower() not in seen_q:
            seen_q.add(q.lower())
            plan.question_templates.append({"question": q, "created_at": tc.when(t, "created_at")})

    ai = ws.get("ai_settings")
    if ai is not None:
        ac = c.at("ai_settings")
        ac.obj(ai)
        plan.ai_settings = {"provider": ac.text(ai, "provider", 40), "model": ac.text(ai, "model", 200),
                            "base_url": ac.text(ai, "base_url", 500), "api_version": ac.text(ai, "api_version", 40),
                            "key_saved": bool(ai.get("key_saved"))}
    return plan


def _plan_project(plan: _Plan, c: _Check, d: dict, tag_ids: dict[str, dict]) -> None:
    pid = c.id(d, "id", required=True)
    # tags by name, for format 1 (no tag ids on highlights): this project's own tag first, then a workspace tag
    by_name = {(t["project_id"], t["name"].lower()): t["id"] for t in tag_ids.values()}

    bodies: dict[str, str] = {}
    for i, t in enumerate(c.list(d, "transcripts")):
        tc = c.at(f"transcript {i + 1}")
        tc.obj(t)
        tid = tc.id(t, "id", required=True)
        body = tc.text(t, "body", 50_000_000, required=True)
        if tid in bodies:
            raise _bad(tc.where, "the same interview appears twice")
        url = tc.text(t, "recording_url", 2000)
        if url is not None and not re.match(r"^https?://[^/?#\s]", url, re.I):
            url = None
            plan.notes.append("A recording link that wasn't a web address was left out.")
        segments = t.get("segments")
        if segments is not None and not isinstance(segments, list):
            raise _bad(tc.where, "segments should be a list")
        bodies[tid] = body
        plan.transcripts.append({"id": tid, "project_id": pid,
                                 "title": tc.text(t, "title", 300, required=True, empty_ok=False),
                                 "participant": tc.text(t, "participant", 200),
                                 "interview_date": tc.day(t, "interview_date"),
                                 "source": tc.text(t, "source", 40) or "paste", "source_ref": tc.text(t, "source_ref", 2000),
                                 "body": body, "segments": segments, "recording_url": url,
                                 "archived_at": tc.when(t, "archived_at"), "created_at": tc.when(t, "created_at")})

    highlights: set[str] = set()
    for i, h in enumerate(c.list(d, "highlights")):
        hc = c.at(f"highlight {i + 1}")
        hc.obj(h)
        hid = hc.id(h, "id", required=True)
        if hid in highlights:
            raise _bad(hc.where, "the same highlight appears twice")
        tid = hc.id(h, "transcript_id")
        if tid is not None and tid not in bodies:
            raise _bad(hc.where, "its interview isn't in the export")
        start, end = hc.int(h, "start_offset"), hc.int(h, "end_offset")
        if (start is None) != (end is None):
            raise _bad(hc.where, "it has only one of start_offset and end_offset")
        if start is not None:
            if tid is None or end <= start or end > len(bodies[tid]):
                raise _bad(hc.where, "its position is outside its interview's text")
        if h.get("tag_ids") is not None or plan.version >= 2:
            tags = [hc.id({"t": x}, "t") for x in hc.list(h, "tag_ids")]
            for t in tags:
                tag = tag_ids.get(t)
                if tag is None or tag["project_id"] not in (None, pid):
                    raise _bad(hc.where, "it has a tag that isn't in the export")
        else:
            tags = []
            for name in hc.list(h, "tags"):
                if not isinstance(name, str):
                    continue
                t = by_name.get((pid, name.lower())) or by_name.get((None, name.lower()))
                if t is None:
                    raise _bad(hc.where, f"its tag {name!r} isn't in the export")
                tags.append(t)
        highlights.add(hid)
        plan.highlights.append({"id": hid, "project_id": pid, "transcript_id": tid, "start_offset": start,
                                "end_offset": end, "start_ms": hc.int(h, "start_ms"), "end_ms": hc.int(h, "end_ms"),
                                "text": hc.text(h, "text", 1_000_000, required=True), "note": hc.text(h, "note", 100_000),
                                "source": hc.text(h, "source", 40) or "manual", "source_ref": hc.text(h, "source_ref", 2000),
                                "created_at": hc.when(h, "created_at"), "tag_ids": list(dict.fromkeys(tags))})

    for i, r in enumerate(c.list(d, "ai_results")):
        rc = c.at(f"saved AI result {i + 1}")
        rc.obj(r)
        tid = rc.id(r, "transcript_id")
        plan.ai_results.append({"id": rc.id(r, "id", required=True), "project_id": pid,
                                "transcript_id": tid if tid in bodies else None, "kind": rc.choice(r, "kind", KINDS),
                                "question": rc.text(r, "question", 20_000), "result": rc.obj(r.get("result"), "a result"),
                                "provider": rc.text(r, "provider", 100, required=True),
                                "model": rc.text(r, "model", 200, required=True), "created_at": rc.when(r, "created_at")})

    reports: dict[str, set[str]] = {}
    for i, r in enumerate(c.list(d, "reports")):
        rc = c.at(f"report {i + 1}")
        rc.obj(r)
        rid = rc.id(r, "id", required=True)
        findings: set[str] = set()
        reports[rid] = findings
        plan.reports.append({"id": rid, "project_id": pid, "title": rc.text(r, "title", 500, required=True),
                             **{k: rc.text(r, k, 200_000) or "" for k in
                                ("summary", "objectives", "limitations", "recommendations")},
                             "created_by": rc.email(r, "created_by"), "created_at": rc.when(r, "created_at"),
                             "updated_at": rc.when(r, "updated_at"), "published_at": rc.when(r, "published_at")})
        for n, f in enumerate(rc.list(r, "findings")):
            fc = rc.at(f"finding {n + 1}")
            fc.obj(f)
            fid = fc.id(f, "id", required=True)
            findings.add(fid)
            plan.findings.append({"id": fid, "report_id": rid, "position": n + 1,
                                  "title": fc.text(f, "title", 2000, required=True), "body": fc.text(f, "body", 200_000) or ""})
        for n, q in enumerate(rc.list(r, "quotes")):
            qc = rc.at(f"quote {n + 1}")
            qc.obj(q)
            fid, hid = qc.id(q, "finding_id"), qc.id(q, "highlight_id")
            if fid is not None and fid not in findings:
                raise _bad(qc.where, "its finding isn't in the report")
            plan.quotes.append({"report_id": rid, "finding_id": fid, "highlight_id": hid if hid in highlights else None,
                                "stance": qc.choice(q, "stance", STANCES, "supports"), "position": n,
                                "quote": qc.text(q, "quote", 1_000_000, required=True),
                                "transcript_title": qc.text(q, "transcript_title", 300),
                                "participant": qc.text(q, "participant", 200),
                                "interview_date": qc.day(q, "interview_date")})

    decisions: set[str] = set()
    for i, x in enumerate(c.list(d, "decisions")):
        dc = c.at(f"decision note {i + 1}")
        dc.obj(x)
        did = dc.id(x, "id", required=True)
        decisions.add(did)
        plan.decisions.append({"id": did, "project_id": pid, "title": dc.text(x, "title", 500, required=True),
                               **{k: dc.text(x, k, 200_000) or "" for k in ("question", "outcome", "rationale")},
                               "status": dc.choice(x, "status", STATUSES, "proposed"),
                               "decided_on": dc.day(x, "decided_on"), "decided_by": dc.text(x, "decided_by", 500),
                               "owner": dc.email(x, "owner"), "created_by": dc.email(x, "created_by"),
                               "created_at": dc.when(x, "created_at"), "updated_at": dc.when(x, "updated_at")})
        for n, e in enumerate(dc.list(x, "evidence")):
            ec = dc.at(f"evidence {n + 1}")
            ec.obj(e)
            hid = ec.id(e, "highlight_id")
            plan.evidence.append({"decision_id": did, "highlight_id": hid if hid in highlights else None,
                                  "stance": ec.choice(e, "stance", STANCES, "supports"), "position": n,
                                  "quote": ec.text(e, "quote", 1_000_000, required=True),
                                  "transcript_title": ec.text(e, "transcript_title", 300),
                                  "participant": ec.text(e, "participant", 200),
                                  "interview_date": ec.day(e, "interview_date")})
        for n, ln in enumerate(dc.list(x, "based_on")):
            lc = dc.at(f"linked report {n + 1}")
            lc.obj(ln)
            rid, fid = lc.id(ln, "report_id"), lc.id(ln, "finding_id")
            rid = rid if rid in reports else None
            fid = fid if rid is not None and fid in reports[rid] else None
            plan.links.append({"decision_id": did, "report_id": rid, "finding_id": fid,
                               "report_title": lc.text(ln, "report_title", 500, required=True),
                               "finding_title": lc.text(ln, "finding_title", 2000)})
        for n, ev in enumerate(dc.list(x, "history")):
            hc = dc.at(f"history line {n + 1}")
            hc.obj(ev)
            plan.events.append({"decision_id": did, "kind": hc.choice(ev, "kind", EVENTS),
                                "status": hc.text(ev, "status", 40), "detail": hc.text(ev, "detail", 2000),
                                "actor_name": hc.text(ev, "by", 320), "created_at": hc.when(ev, "at")})

    targets = {"highlight": highlights, "transcript": set(bodies), "report": set(reports), "decision": decisions}
    comments: dict[str, tuple[str, str]] = {}
    rows = []
    for i, x in enumerate(c.list(d, "comments")):
        cc = c.at(f"comment {i + 1}")
        cc.obj(x)
        cid = cc.id(x, "id", required=True)
        on = cc.choice(x, "on", tuple(TARGET_KINDS))
        on_id = cc.id(x, "on_id", required=True)
        if on_id not in targets[on]:
            raise _bad(cc.where, f"the {on} it is on isn't in the export")
        comments[cid] = (on, on_id)
        rows.append((cc, x, cid, on, on_id))
    for cc, x, cid, on, on_id in rows:
        parent = cc.id(x, "reply_to")
        if parent is not None and comments.get(parent) != (on, on_id):
            raise _bad(cc.where, "it replies to a comment that isn't in the export")
        plan.comments.append({"id": cid, "project_id": pid, "on": on, "on_id": on_id, "parent_id": parent,
                              "author": cc.email(x, "author"), "author_name": cc.text(x, "author_name", 320),
                              "body": cc.text(x, "body", 100_000, required=True), "created_at": cc.when(x, "created_at"),
                              "edited_at": cc.when(x, "edited_at"), "deleted": cc.bool(x, "deleted"),
                              "mentions": [e.strip().lower() for e in cc.list(x, "mentions")
                                           if isinstance(e, str) and "@" in e]})
    # replies after the comment they answer (the export is in time order, but don't rely on it)
    plan.comments.sort(key=lambda r: (r["parent_id"] is not None,))


# --- people ----------------------------------------------------------------------------------------------------

def _people(db: Session, ws: Workspace, plan: _Plan, importer: User, add_members: bool, res: Result,
            write: bool) -> dict[str, uuid.UUID]:
    """Email -> user id of everyone who is a member of ``ws`` once the import is done (adding them if asked)."""
    present = {u.email: u.id for u, in db.execute(
        select(User).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == ws.id))}
    wanted = [m for m in plan.members if m["email"] not in present]
    accounts = {u.email: u for u in db.scalars(select(User).where(
        User.email.in_([m["email"] for m in wanted]), User.email_confirmed_at.is_not(None),
        User.service_workspace_id.is_(None))) if not auth.address_in_doubt(u)} if wanted else {}
    owners_first = sorted(wanted, key=lambda m: ROLES.index(m["role"]))
    room_used = 0
    for m in owners_first:
        label = f"{m['email']} ({m['role']})"
        u = accounts.get(m["email"])
        if u is None:
            res.members_not_here.append(label)
            continue
        if not add_members:
            res.members_skipped.append(label)
            continue
        if workspace_rules.join_problem(ws, u.email):  # the owner limited who can join (app/workspace_rules.py)
            res.members_outside.append(label)
            continue
        role, paused = m["role"], None
        if role != "viewer":
            if write:
                problem = billing.member_limit_problem(db, ws, role=role)
            else:  # dry run: count the editors this import would add so far
                st = billing.state(db, ws)
                limit = st.plan.max_members if st.hosted and st.plan else None
                problem = None if limit is None else ("full" if st.members + room_used >= limit else None)
                if st.hosted and st.plan is None:
                    problem = "no plan"
            if problem:
                role, paused = "viewer", m["role"]
            else:
                room_used += 1
        (res.members_paused if paused else res.members_added).append(label)
        present[m["email"]] = u.id
        if write:
            member = auth.add_member(db, ws.id, u.id, role)
            member.paused_role = paused
            db.flush()
    return present


# --- writing -----------------------------------------------------------------------------------------------------

def _remap(db: Session, plan: _Plan) -> dict[str, str]:
    """Old id -> id to use here: the same where this server doesn't have it, a new one where it does."""
    groups = ((Project, plan.projects), (Tag, plan.tags), (Transcript, plan.transcripts), (Highlight, plan.highlights),
              (AIResult, plan.ai_results), (Report, plan.reports), (ReportFinding, plan.findings),
              (Decision, plan.decisions), (Comment, plan.comments), (CrossAnswer, plan.cross),
              (EvidenceCheck, plan.checks), (SavedSearch, plan.searches), (Collection, plan.collections))
    out: dict[str, str] = {}
    for model, rows in groups:
        ids = [r["id"] for r in rows]
        taken = set()
        for start in range(0, len(ids), 5000):
            chunk = [uuid.UUID(i) for i in ids[start:start + 5000]]
            taken |= {str(i) for i in db.scalars(select(model.id).where(model.id.in_(chunk)))}
        for i in ids:
            out[i] = str(uuid.uuid4()) if i in taken or i in out else i
    return out


def _deep(v, ids: dict[str, str]):
    """Copy of a JSON value with every id in ``ids`` replaced inside its strings (AI results, search settings)."""
    if isinstance(v, str):
        return UUID_RE.sub(lambda m: ids.get(m.group(0).lower(), m.group(0)), v)
    if isinstance(v, list):
        return [_deep(x, ids) for x in v]
    if isinstance(v, dict):
        return {_deep(k, ids): _deep(x, ids) for k, x in v.items()}
    return v


def _u(ids: dict[str, str], v: str | None) -> uuid.UUID | None:
    return uuid.UUID(ids.get(v, v)) if v is not None else None


def _ts(row: dict, *keys) -> dict:
    """created_at/updated_at to set explicitly, only where the export has them (else the database default)."""
    return {k: row[k] for k in keys if row.get(k) is not None}


def is_empty(db: Session, ws: Workspace) -> bool:
    """Nothing to overwrite: no projects, tags, saved searches or cross-project AI answers."""
    for q in (select(Project.id).where(Project.workspace_id == ws.id),
              select(Tag.id).where(Tag.workspace_id == ws.id),
              select(SavedSearch.id).where(SavedSearch.workspace_id == ws.id),
              select(CrossAnswer.id).where(CrossAnswer.workspace_id == ws.id),
              select(EvidenceCheck.id).where(EvidenceCheck.workspace_id == ws.id),
              select(Collection.id).where(Collection.workspace_id == ws.id)):
        if db.scalar(q.limit(1)) is not None:
            return False
    return True


NOT_EMPTY = ("This workspace already has projects or tags in it, and an import never mixes with or overwrites "
             "existing research. Create a new workspace and import there.")


def run(db: Session, ws: Workspace, data: bytes, importer: User, *, add_members: bool = False,
        dry_run: bool = False, request: Request | None = None) -> Result:
    """Check ``data`` and, unless ``dry_run``, import it into the empty workspace ``ws``. Raises ImportProblem
    with nothing written. The caller commits."""
    if not is_empty(db, ws):
        raise ImportProblem(NOT_EMPTY)
    plan = _plan(read_export(data))
    res = Result(plan.version, plan.source_name, notes=list(plan.notes))
    res.counts = {"projects": len(plan.projects), "interviews": len(plan.transcripts),
                  "highlights": len(plan.highlights), "tags": len(plan.tags), "reports": len(plan.reports),
                  "decision notes": len(plan.decisions), "comments": len(plan.comments),
                  "saved AI results": len(plan.ai_results), "AI answers across projects": len(plan.cross),
                  "evidence checks": len(plan.checks), "saved searches": len(plan.searches),
                  "collections": len(plan.collections), "question templates": len(plan.question_templates)}
    if plan.ai_settings and plan.ai_settings.get("key_saved"):
        res.notes.append("The AI key wasn't in the export (keys never are). Enter it again under AI settings.")
    if plan.version == 1:
        res.notes.append("This export is in the older format 1, which didn't keep who could see private projects, "
                         "saved searches or @mentions, so those aren't brought back.")
    if dry_run:
        _people(db, ws, plan, importer, add_members, res, write=False)
        ids = _remap(db, plan)
        res.ids_replaced = sum(1 for k, v in ids.items() if k != v)
        res.counts["saved searches"] = len(_searches_kept(plan, _known(db, ws, plan, importer, res)))
        return res
    billing.check_writable(db, ws)
    db.info["no_automation"] = True  # imported interviews and highlights don't set off webhooks or tagging rules
    try:
        with db.begin_nested():
            _write(db, ws, plan, importer, add_members, res)
        db.flush()
    finally:
        db.info.pop("no_automation", None)
    res.written = True
    audit.record(db, "workspace.imported", request=request, actor=importer, workspace_id=ws.id, target=ws.name,
                 source=plan.source_name[:200], format_version=plan.version,
                 **{k.replace(" ", "_"): v for k, v in res.counts.items()},
                 members_added=len(res.members_added) + len(res.members_paused))
    for label in res.members_added + res.members_paused:
        email, role = label.rsplit(" (", 1)
        audit.record(db, "member.added", request=request, actor=importer, workspace_id=ws.id, target=email,
                     role=role.rstrip(")"), via="workspace import")
    return res


def _known(db: Session, ws: Workspace, plan: _Plan, importer: User, res: Result) -> dict[str, uuid.UUID]:
    """Dry run: who would be a member after the import (without adding anyone)."""
    out = {u.email: u.id for u, in db.execute(
        select(User).join(WorkspaceMember, WorkspaceMember.user_id == User.id).where(WorkspaceMember.workspace_id == ws.id))}
    added = {label.rsplit(" (", 1)[0] for label in res.members_added + res.members_paused}
    if added:
        out |= {u.email: u.id for u in db.scalars(select(User).where(User.email.in_(added)))}
    return out


def _searches_kept(plan: _Plan, people: dict[str, uuid.UUID]) -> list[dict]:
    return [s for s in plan.searches if s["owner"] in people]


def _write(db: Session, ws: Workspace, plan: _Plan, importer: User, add_members: bool, res: Result) -> None:
    people = _people(db, ws, plan, importer, add_members, res, write=True)
    ids = _remap(db, plan)
    res.ids_replaced = sum(1 for k, v in ids.items() if k != v)

    def who(email: str | None) -> uuid.UUID | None:
        return people.get(email) if email else None

    for p in plan.projects:
        db.add(Project(id=_u(ids, p["id"]), workspace_id=ws.id, name=p["name"], description=p["description"],
                       private=p["private"], **_ts(p, "created_at")))
    db.flush()
    for p in plan.projects:
        for email in dict.fromkeys(p["people"]):
            if p["private"] and email in people:
                db.add(ProjectMember(project_id=_u(ids, p["id"]), user_id=people[email], added_by=importer.id))
        for email, role in dict(p["roles"]).items():  # roles on one project (step 74)
            if email in people and auth.member_role(db, db.get(User, people[email]), ws.id) != "owner":
                db.add(ProjectRole(project_id=_u(ids, p["id"]), user_id=people[email], role=role, set_by=importer.id))
    roles = {c.name.lower(): c for c in db.scalars(select(CustomRole).where(CustomRole.workspace_id == ws.id))}
    for r in plan.custom_roles:
        if r["name"].lower() not in roles:  # one the owner already made here stays as they made it
            roles[r["name"].lower()] = cr = CustomRole(workspace_id=ws.id, name=r["name"], permissions=r["permissions"])
            db.add(cr)
    db.flush()
    for m in plan.members:
        wm = db.get(WorkspaceMember, (ws.id, people[m["email"]])) if m["custom_role"] and m["email"] in people else None
        if wm is not None and wm.role == "viewer" and wm.paused_role is None and m["custom_role"].lower() in roles:
            wm.custom_role_id = roles[m["custom_role"].lower()].id
    for t in plan.tags:
        db.add(Tag(id=_u(ids, t["id"]), workspace_id=ws.id, project_id=_u(ids, t["project_id"]), name=t["name"],
                   color=t["color"], description=t["description"], **_ts(t, "created_at")))
    db.info["archive_edit_ok"] = True  # archived interviews come with their highlights (app/retention.py)
    for t in plan.transcripts:
        db.add(Transcript(id=_u(ids, t["id"]), project_id=_u(ids, t["project_id"]), title=t["title"],
                          participant=t["participant"], interview_date=t["interview_date"], source=t["source"],
                          source_ref=t["source_ref"], body=t["body"], segments=t["segments"],
                          recording_url=t["recording_url"], archived_at=t["archived_at"], **_ts(t, "created_at")))
    db.flush()
    for h in plan.highlights:
        db.add(Highlight(id=_u(ids, h["id"]), project_id=_u(ids, h["project_id"]), transcript_id=_u(ids, h["transcript_id"]),
                         start_offset=h["start_offset"], end_offset=h["end_offset"], start_ms=h["start_ms"],
                         end_ms=h["end_ms"], text=h["text"], note=h["note"], source=h["source"],
                         source_ref=h["source_ref"], **_ts(h, "created_at")))
    db.flush()
    for h in plan.highlights:
        for t in h["tag_ids"]:
            db.add(HighlightTag(highlight_id=_u(ids, h["id"]), tag_id=_u(ids, t)))
    for r in plan.ai_results:
        db.add(AIResult(id=_u(ids, r["id"]), project_id=_u(ids, r["project_id"]), transcript_id=_u(ids, r["transcript_id"]),
                        kind=r["kind"], question=r["question"], result=_deep(r["result"], ids), provider=r["provider"],
                        model=r["model"], **_ts(r, "created_at")))
    for r in plan.reports:
        db.add(Report(id=_u(ids, r["id"]), project_id=_u(ids, r["project_id"]), title=r["title"], summary=r["summary"],
                      objectives=r["objectives"], limitations=r["limitations"], recommendations=r["recommendations"],
                      created_by=who(r["created_by"]), **_ts(r, "created_at", "updated_at", "published_at")))
    db.flush()
    for f in plan.findings:
        db.add(ReportFinding(id=_u(ids, f["id"]), report_id=_u(ids, f["report_id"]), position=f["position"],
                             title=f["title"], body=f["body"]))
    db.flush()
    seen_quotes = set()
    for q in plan.quotes:
        key = (q["report_id"], q["finding_id"], q["highlight_id"])
        if q["highlight_id"] is not None and key in seen_quotes:
            continue
        seen_quotes.add(key)
        db.add(ReportQuote(report_id=_u(ids, q["report_id"]), finding_id=_u(ids, q["finding_id"]),
                           highlight_id=_u(ids, q["highlight_id"]), stance=q["stance"], position=q["position"],
                           quote=q["quote"], transcript_title=q["transcript_title"], participant=q["participant"],
                           interview_date=q["interview_date"]))
    for d in plan.decisions:
        db.add(Decision(id=_u(ids, d["id"]), project_id=_u(ids, d["project_id"]), title=d["title"],
                        question=d["question"], outcome=d["outcome"], rationale=d["rationale"], status=d["status"],
                        decided_on=d["decided_on"], decided_by=d["decided_by"], owner_id=who(d["owner"]),
                        created_by=who(d["created_by"]), **_ts(d, "created_at", "updated_at")))
    db.flush()
    seen_ev = set()
    for e in plan.evidence:
        key = (e["decision_id"], e["highlight_id"])
        if e["highlight_id"] is not None and key in seen_ev:
            continue
        seen_ev.add(key)
        db.add(DecisionEvidence(decision_id=_u(ids, e["decision_id"]), highlight_id=_u(ids, e["highlight_id"]),
                                stance=e["stance"], position=e["position"], quote=e["quote"],
                                transcript_title=e["transcript_title"], participant=e["participant"],
                                interview_date=e["interview_date"]))
    for ln in plan.links:
        db.add(DecisionLink(decision_id=_u(ids, ln["decision_id"]), report_id=_u(ids, ln["report_id"]),
                            finding_id=_u(ids, ln["finding_id"]), report_title=ln["report_title"],
                            finding_title=ln["finding_title"]))
    for ev in plan.events:
        db.add(DecisionEvent(decision_id=_u(ids, ev["decision_id"]), kind=ev["kind"], status=ev["status"],
                             detail=ev["detail"], actor_name=ev["actor_name"], **_ts(ev, "created_at")))
    db.flush()
    for x in plan.comments:
        author = who(x["author"])
        name = None if author else (x["author_name"] or x["author"])
        target = {TARGET_KINDS[x["on"]]: _u(ids, x["on_id"])}
        db.add(Comment(id=_u(ids, x["id"]), project_id=_u(ids, x["project_id"]), parent_id=_u(ids, x["parent_id"]),
                       author_id=author, author_name=name, body=x["body"],
                       edited_at=x["edited_at"], deleted_at=(x["edited_at"] or x["created_at"] or func.now())
                       if x["deleted"] else None, **target, **_ts(x, "created_at")))
        db.flush()
        for email in dict.fromkeys(x["mentions"]):
            if email in people:
                db.add(CommentMention(comment_id=_u(ids, x["id"]), user_id=people[email]))
    for r in plan.cross:
        db.add(CrossAnswer(id=_u(ids, r["id"]), workspace_id=ws.id, asked_by=who(r["asked_by"]), question=r["question"],
                           project_ids=[_u(ids, p) for p in r["project_ids"]], result=_deep(r["result"], ids),
                           provider=r["provider"], model=r["model"], **_ts(r, "created_at")))
    for r in plan.checks:
        db.add(EvidenceCheck(id=_u(ids, r["id"]), workspace_id=ws.id, asked_by=who(r["asked_by"]),
                             decision_id=_u(ids, r["decision_id"]), claim=r["claim"],
                             project_ids=[_u(ids, p) for p in r["project_ids"]], result=_deep(r["result"], ids),
                             provider=r["provider"], model=r["model"], **_ts(r, "created_at")))
    kept = _searches_kept(plan, people)
    if len(kept) < len(plan.searches):
        res.notes.append(f"{len(plan.searches) - len(kept)} saved search{'es' if len(plan.searches) - len(kept) != 1 else ''} "
                         "belonged to people who aren't members here, so they weren't brought in.")
    res.counts["saved searches"] = len(kept)
    for s in kept:
        db.add(SavedSearch(id=_u(ids, s["id"]), user_id=people[s["owner"]], workspace_id=ws.id,
                           project_id=_u(ids, s["project_id"]), name=s["name"], params=_deep(s["params"], ids),
                           **_ts(s, "created_at", "updated_at")))
    for t in plan.templates:
        db.add(ReportTemplate(workspace_id=ws.id, project_id=_u(ids, t["project_id"]), name=t["name"],
                              description=t["description"], sections=t["sections"], findings=t["findings"],
                              **_ts(t, "created_at")))
    if plan.templates:
        res.counts["report templates"] = len(plan.templates)
    for col in plan.collections:
        db.add(Collection(id=_u(ids, col["id"]), workspace_id=ws.id, name=col["name"], description=col["description"],
                          created_by=who(col["created_by"]), **_ts(col, "created_at", "updated_at")))
    db.flush()
    for col in plan.collections:
        for h in col["highlight_ids"]:
            db.add(CollectionItem(collection_id=_u(ids, col["id"]), highlight_id=_u(ids, h)))
    # the workspace's own AI setup (allowed in an "empty" workspace) wins over the export's, as _ai_settings does
    if plan.ai_instructions and db.get(AIInstructions, ws.id) is None:
        db.add(AIInstructions(workspace_id=ws.id, body=plan.ai_instructions, updated_by=importer.id))
    have = {q.lower() for q in db.scalars(select(AIQuestionTemplate.question)
                                          .where(AIQuestionTemplate.workspace_id == ws.id))}
    for t in plan.question_templates:
        if t["question"].lower() in have:
            continue
        db.add(AIQuestionTemplate(workspace_id=ws.id, question=t["question"], created_by=importer.id,
                                  **_ts(t, "created_at")))
    _ai_settings(db, ws, plan, res)
    db.flush()


def _ai_settings(db: Session, ws: Workspace, plan: _Plan, res: Result) -> None:
    a = plan.ai_settings
    if not a or not a.get("provider") or db.get(WorkspaceAISettings, ws.id) is not None:
        return
    from app.ai import endpoints
    from app.ai.providers import PROVIDERS, AIError
    provider = a["provider"].strip().lower()
    if provider not in PROVIDERS - {"fake"}:
        res.notes.append("The AI settings in the export name a provider this server doesn't have, so they were left out.")
        return
    url, version = a.get("base_url"), a.get("api_version")
    try:
        if provider == "openai":
            url = endpoints.normalize(url or "")
            endpoints.check_reachable_from_here(url)
        elif provider == "azure":
            url, _, version = endpoints.normalize_azure(url or "", version)
            endpoints.check_reachable_from_here(url)
        else:
            url = version = None
    except AIError as e:
        res.notes.append(f"The AI server in the export wasn't set up here: {e}")
        return
    db.add(WorkspaceAISettings(workspace_id=ws.id, provider=provider, model=a.get("model"), base_url=url,
                               api_version=version))


SINGULAR = {"projects": "project", "interviews": "interview", "highlights": "highlight", "tags": "tag",
            "reports": "report", "decision notes": "decision note", "comments": "comment",
            "saved AI results": "saved AI result", "AI answers across projects": "AI answer across projects",
            "evidence checks": "evidence check", "saved searches": "saved search"}


def count_label(key: str, n: int) -> str:
    """"1 project", "3 projects"."""
    return f"{n} {SINGULAR.get(key, key) if n == 1 else key}"


def summary_line(res: Result) -> str:
    """One sentence for a flash message or the API."""
    parts = [count_label(k, n) for k, n in res.counts.items() if n]
    what = ", ".join(parts) if parts else "an empty workspace"
    return f"{'Imported' if res.written else 'Ready to import'} {what} from {res.source_name}."




def reports_sections() -> tuple[str, ...]:
    from app import reports
    return reports.SECTIONS
