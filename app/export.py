"""Workspace export: everything a workspace holds, as one zip file.

Layout (format_version 1):

    README.txt
    workspace.json                  workspace, members, tags, projects (with transcript lists), AI settings (never the key),
                                    AI answers asked across projects, AI evidence checks
    tags.csv                        every tag with its scope and highlight count
    projects/<NN>-<name>/project.json        the project, full transcripts (text + timed segments),
                                             highlights with tag names, saved AI results, reports,
                                             decision notes, comments
    projects/<NN>-<name>/highlights.csv      one row per highlight
    projects/<NN>-<name>/transcripts/<NN>-<title>.txt   each transcript's text

Only workspace owners can export. Each export is recorded in the audit log, and
every transcript in it in the transcript access log.
"""
import csv
import io
import json
import re
import uuid
import zipfile
from datetime import date, datetime, timezone

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import access_log, audit, comments, decisions, reports
from app.ai import cross, evidence
from app.recording import play_link
from app.models import (AIResult, Highlight, HighlightTag, Project, Tag, Transcript, User, Workspace,
                        WorkspaceAISettings, WorkspaceMember)

FORMAT_VERSION = 1

README = """Vaundro workspace export
=======================

Workspace: {name} ({slug})
Exported:  {when} UTC by {who}

workspace.json   The workspace, its members and roles, tags, projects and AI settings, and
                 AI answers asked across several projects (cross_project_answers) and AI
                 evidence checks of claims and decisions (evidence_checks).
                 Saved AI keys are never exported.
tags.csv         Every tag, its scope (a project, or the whole workspace) and how many
                 highlights carry it.
projects/        One folder per project:
  project.json     Full transcripts (text and timed segments), highlights with their tags
                   and positions, saved AI results (themes, summaries, answers), and
                   research reports with their findings and quotes, decision
                   notes with their evidence, linked reports and history, and
                   comments (what each is on, who wrote it and when).
  highlights.csv   One row per highlight, for spreadsheets.
  transcripts/     Each transcript as a plain UTF-8 text file.

Highlight offsets (start_offset, end_offset) are character positions in the transcript
text. Times (start_ms, end_ms) are milliseconds from the start of the recording.

recording_url is the link a team saved to its own copy of an interview's recording.
recording_link opens that recording at the highlight's time where the host allows it.
Vaundro never kept the recordings themselves, so they are not in this export.
"""


def _safe(name: str, n: int) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", name or "").strip("-.")[:60] or "untitled"
    return f"{n:02d}-{base}"


def _iso(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    return v


def _json_default(v):
    out = _iso(v)
    if out is v:
        raise TypeError(f"cannot export {type(v).__name__}")
    return out


def _cell(v) -> str:
    """CSV cell; text that a spreadsheet would run as a formula gets a leading apostrophe."""
    s = "" if v is None else str(_iso(v))
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def _csv(rows: list[list], header: list[str]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        w.writerow([_cell(v) for v in r])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM so Excel reads UTF-8


def _dump(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, indent=2, default=_json_default).encode("utf-8")


def build_export(db: Session, ws: Workspace, who: User) -> tuple[bytes, list[Transcript]]:
    """The zip file's bytes, and the transcripts it contains (for the access log)."""
    when = datetime.now(timezone.utc)
    members = db.execute(select(WorkspaceMember, User).join(User, User.id == WorkspaceMember.user_id)
                         .where(WorkspaceMember.workspace_id == ws.id).order_by(WorkspaceMember.created_at)).all()
    projects = db.scalars(select(Project).where(Project.workspace_id == ws.id).order_by(Project.created_at)).all()
    tags = db.scalars(select(Tag).where(Tag.workspace_id == ws.id).order_by(Tag.name)).all()
    tag_by_id = {t.id: t for t in tags}
    counts = dict(db.execute(select(HighlightTag.tag_id, func.count()).where(HighlightTag.tag_id.in_(list(tag_by_id)))
                             .group_by(HighlightTag.tag_id)).all()) if tag_by_id else {}
    project_names = {p.id: p.name for p in projects}
    ai = db.get(WorkspaceAISettings, ws.id)

    buf = io.BytesIO()
    all_transcripts: list[Transcript] = []
    index_projects = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README.format(name=ws.name, slug=ws.slug, when=when.strftime("%Y-%m-%d %H:%M"),
                                               who=who.email))
        for pn, p in enumerate(projects, 1):
            pdir = f"projects/{_safe(p.name, pn)}"
            transcripts = db.scalars(select(Transcript).where(Transcript.project_id == p.id)
                                     .order_by(Transcript.created_at)).all()
            highlights = db.scalars(select(Highlight).where(Highlight.project_id == p.id)
                                    .order_by(Highlight.transcript_id, Highlight.start_offset, Highlight.created_at)).all()
            results = db.scalars(select(AIResult).where(AIResult.project_id == p.id).order_by(AIResult.created_at)).all()
            titles = {t.id: t for t in transcripts}

            def rec_link(h: Highlight) -> str | None:
                t = titles.get(h.transcript_id)
                link = play_link(t.recording_url if t else None, h.start_ms)
                return link.href if link else None
            t_files = {}
            for tn, t in enumerate(transcripts, 1):
                t_files[t.id] = f"transcripts/{_safe(t.title, tn)}.txt"
                z.writestr(f"{pdir}/{t_files[t.id]}", t.body)
            all_transcripts.extend(transcripts)
            z.writestr(f"{pdir}/project.json", _dump({
                "id": p.id, "name": p.name, "description": p.description, "private": p.private, "created_at": p.created_at,
                "transcripts": [{"id": t.id, "title": t.title, "participant": t.participant,
                                 "interview_date": t.interview_date, "source": t.source, "source_ref": t.source_ref,
                                 "recording_url": t.recording_url, "created_at": t.created_at, "file": t_files[t.id], "body": t.body,
                                 "segments": t.segments} for t in transcripts],
                "highlights": [{"id": h.id, "transcript_id": h.transcript_id, "text": h.text, "note": h.note,
                                "start_offset": h.start_offset, "end_offset": h.end_offset, "start_ms": h.start_ms,
                                "end_ms": h.end_ms, "recording_link": rec_link(h), "source": h.source, "source_ref": h.source_ref,
                                "created_at": h.created_at, "tags": [t.name for t in h.tags]} for h in highlights],
                "ai_results": [{"id": r.id, "kind": r.kind, "transcript_id": r.transcript_id, "question": r.question,
                                "result": r.result, "provider": r.provider, "model": r.model,
                                "created_at": r.created_at} for r in results],
                "reports": reports.export_rows(db, p.id),
                "decisions": decisions.export_rows(db, p.id),
                "comments": comments.export_rows(db, p.id),
            }))
            z.writestr(f"{pdir}/highlights.csv", _csv(
                [[h.id, titles[h.transcript_id].title if h.transcript_id in titles else "",
                  titles[h.transcript_id].participant if h.transcript_id in titles else "", h.text, h.note,
                  ", ".join(t.name for t in h.tags), h.start_offset, h.end_offset, h.start_ms, h.end_ms, h.source,
                  h.created_at, rec_link(h)] for h in highlights],
                ["id", "transcript", "participant", "text", "note", "tags", "start_offset", "end_offset",
                 "start_ms", "end_ms", "source", "created_at", "recording_link"]))
            index_projects.append({"id": p.id, "name": p.name, "folder": pdir,
                                   "transcripts": [{"id": t.id, "title": t.title, "file": f"{pdir}/{t_files[t.id]}"}
                                                   for t in transcripts],
                                   "highlight_count": len(highlights)})
        z.writestr("tags.csv", _csv(
            [[t.id, t.name, project_names.get(t.project_id, "") if t.project_id else "workspace", t.color,
              t.description, counts.get(t.id, 0)] for t in tags],
            ["id", "name", "scope", "color", "description", "highlight_count"]))
        z.writestr("workspace.json", _dump({
            "format_version": FORMAT_VERSION, "exported_at": when, "exported_by": who.email,
            "workspace": {"id": ws.id, "name": ws.name, "slug": ws.slug, "created_at": ws.created_at},
            "members": [{"email": u.email, "name": u.name, "role": m.role, "joined_at": m.created_at}
                        for m, u in members],
            "tags": [{"id": t.id, "name": t.name, "project_id": t.project_id, "color": t.color,
                      "description": t.description, "highlight_count": counts.get(t.id, 0)} for t in tags],
            "projects": index_projects,
            "cross_project_answers": cross.export_rows(db, ws),
            "evidence_checks": evidence.export_rows(db, ws),
            "ai_settings": ({"provider": ai.provider, "model": ai.model, "base_url": ai.base_url,
                             "api_version": ai.api_version, "key_saved": bool(ai.api_key_encrypted)}
                            if ai else None),
        }))
    return buf.getvalue(), all_transcripts


def filename(ws: Workspace) -> str:
    return f"vaundro-{re.sub(r'[^A-Za-z0-9-]+', '-', ws.slug)}-{datetime.now(timezone.utc):%Y%m%d}.zip"


def export_response(db: Session, request: Request, ws: Workspace, user: User) -> Response:
    """Build the zip, log the export and every transcript in it, and send it as a download."""
    data, transcripts = build_export(db, ws, user)
    ip = request.client.host if request.client else None
    for t in transcripts:
        access_log.record_view(db, t, ws.id, user, "export", ip)
    audit.record(db, "workspace.exported", request=request, actor=user, workspace_id=ws.id, target=ws.name,
                 transcripts=len(transcripts), bytes=len(data))
    db.commit()
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{filename(ws)}"', "Cache-Control": "no-store"})
