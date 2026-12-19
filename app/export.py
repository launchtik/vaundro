"""Workspace export: everything a workspace holds, as one zip file, which another Vaundro server can load back in
(app/workspace_import.py).

Layout (format_version 2; version 1 had no manifest.json, tag ids, project members, saved searches or mentions):

    README.txt
    workspace.json                  workspace, members, tags, projects (with transcript lists), AI settings (never the key),
                                    AI answers asked across projects, AI evidence checks
    tags.csv                        every tag with its scope and highlight count
    projects/<NN>-<name>/project.json        the project, full transcripts (text + timed segments),
                                             highlights with tag names, saved AI results, reports,
                                             decision notes, comments
    projects/<NN>-<name>/highlights.csv      one row per highlight
    projects/<NN>-<name>/transcripts/<NN>-<title>.txt   each transcript's text
    manifest.json                   format version, counts, and the SHA-256 of every other file (checked on import)

Never in an export: passwords, two-factor secrets and recovery codes, API tokens, sessions, invite links and saved AI
keys. Vaundro doesn't keep recordings (only links to the team's own copy), so there are none to export.
Every table is either exported or listed in NOT_EXPORTED below (tests/test_workspace_import.py checks).

Only workspace owners can export. Each export is recorded in the audit log, and
every transcript in it in the transcript access log.
"""
import csv
import hashlib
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

from app import access_log, audit, comments, decisions, report_templates, reports
from app.ai import cross, evidence
from app.recording import play_link
from app.models import (AIInstructions, AIQuestionTemplate, AIResult, Collection, CollectionItem, Comment,
                        CommentMention, CrossAnswer, CustomRole, Decision, EvidenceCheck, Highlight, HighlightTag,
                        Project, ProjectMember, ProjectRole, Report, SavedSearch, Tag, Transcript, User, Workspace, WorkspaceAISettings,
                        WorkspaceMember)

FORMAT_VERSION = 2

# Tables whose rows never go into an export, and why. Anything else that belongs to a workspace is exported.
NOT_EXPORTED = {
    "users": "only each member's email, name and role",
    "user_sessions": "secret", "user_recovery_codes": "secret", "login_challenges": "secret",
    "user_identities": "sign-in links to Google, Apple and GitHub accounts belong to the server",
    "api_tokens": "secret", "workspace_invites": "secret (invite links)", "email_links": "secret",
    "workspace_ai_settings": "provider, model and server only; never the key",
    "audit_events": "the server's own record; stays where it happened",
    "security_alerts": "the server's own record; stays where it happened",
    "security_alert_settings": "owners' alert limits; set again on the new server",
    "org_ai_policies": "a Business plan's AI policy; belongs to the subscription, not a workspace",
    "transcript_views": "the server's own record; stays where it happened",
    "railway_audit_events": "server", "railway_audit_runs": "server", "backup_runs": "server",
    "restore_drills": "server", "alert_state": "server", "mail_counts": "server", "transcription_workers": "server",
    "billing_subscriptions": "billing belongs to the server that bills", "billing_webhook_events": "billing",
    "billing_notices": "billing", "billing_orders": "billing", "org_admins": "billing (Business organization admins)",
    "org_templates": "a Business organization's, not one workspace's; what it added is exported as tags and templates",
    "transcription_usage": "billing", "usage_counts": "server analytics",
    "usage_seen": "server analytics", "workspace_onboarding": "server analytics",
    "api_rate_counts": "server (API rate limits)",
    "import_batches": "the record of each upload stays where it happened",
    "import_staged_files": "files waiting for a decision, kept a day at most",
    "support_tickets": "an account's requests to this server's operator, not the workspace's research",
    "support_messages": "support (see support_tickets)", "support_templates": "the operator's saved replies",
    "transcription_jobs": "work in progress on this server", "transcription_audio": "recordings are never kept",
    "notifications": "each person's inbox; the comments and mentions themselves are exported",
    "notification_prefs": "each person's own email choices, and the key that signs their stop links",
    "digest_optouts": "each person's own email choices",
    "workspace_email_settings": "emails from the new server start off; its owners choose again",
    "digest_sends": "the server's own record of digests it sent",
    "alembic_version": "server",
    "bin_items": "deleted items wait in the recycle bin on this server; restore one before exporting to include it",
    "report_versions": "earlier versions stay on this server; the export holds each report as it is now",
    "decision_versions": "earlier versions stay on this server; the export holds each decision note as it is now",
    "webhook_endpoints": "addresses and signing secrets belong to this server's set-up; add them again on the new one",
    "webhook_deliveries": "the server's own record of messages it sent",
    "integration_settings": "service tokens belong to this server's set-up; connect them again on the new one",
    "report_schedules": "the new server's owners set their own schedules",
    "redaction_rules": "set up on this server by its owners; set them again on the new one",
    "tag_rules": "automation set up on this server; the tags it added are exported, and rules are made again there",
    "report_shares": "secret (links to reports); links never move to another server",
    "portals": "client access (step 78); set up again on the new server. Clients' comments are exported with reports",
    "portal_people": "client access; invite them again on the new server", "portal_sessions": "secret",
    "portal_items": "client access; publish again on the new server", "portal_views": "the server's own record",
    "report_settings": "workspace setting (report logo, colour, footer, approval); set it again on the new server",
    "report_reviewers": "workspace setting (who approves reports); set it again on the new server",
    "report_share_views": "the server's own record of who opened a shared link; stays where it happened",
    "transcript_versions": "earlier versions stay on this server; the export holds each interview as it is now",
    "tag_versions": "earlier versions stay on this server; the export holds each tag as it is now",
    "export_schedules": "the new server's owners set their own schedule",
    "scheduled_exports": "earlier exports stay on this server (an export never holds other exports)",
    "export_emails": "each owner's own email choices",
    "tag_suggestions": "AI suggestions waiting on this server; accepted ones are exported as the tags they added",
    "retention_rules": "set up on this server by its owners; set it again on the new one",
    "retention_notices": "warnings sent on this server; a rule on the new server warns again before deleting",
    "meaning_items": "search by meaning: made again from the interviews and highlights",
    "meaning_vectors": "search by meaning: made again from the interviews and highlights",
    "tag_suggestion_runs": "the server's own record of AI requests it made",
    "automation_settings": "automation set up on this server (it spends the AI key and notifies people); owners "
                           "switch automations on again on the new one",
    "automation_runs": "the server's own record of AI requests it made",
    "automation_theme_reviews": "the server's own record of review tasks it made",
}

README = """Vaundro workspace export
=======================

Workspace: {name} ({slug})
Exported:  {when} UTC by {who}

workspace.json   The workspace, its members and roles, tags, projects and AI settings,
                 AI answers asked across several projects (cross_project_answers), AI
                 evidence checks of claims and decisions (evidence_checks), and each
                 member's saved searches, collections of highlights, and the team's AI
                 instructions and question templates. Saved AI keys are never exported, and neither
                 are passwords, two-factor secrets, API tokens or invite links.
manifest.json    The format version, counts, and a SHA-256 checksum of every other file.
                 Another Vaundro server checks it before loading this export back in
                 (Workspace settings, Import), so an edited or damaged file is refused.
tags.csv         Every tag, its scope (a project, or the whole workspace) and how many
                 highlights carry it.
projects/        One folder per project:
  project.json     Who may see the project if it is private (members), full transcripts
                   (text and timed segments), highlights with their tags and positions, saved AI results (themes, summaries, answers), and
                   research reports with their findings and quotes, decision
                   notes with their evidence, linked reports and history, and
                   comments (what each is on, who wrote it, who it mentions and when).
  highlights.csv   One row per highlight, for spreadsheets.
  transcripts/     Each transcript as a plain UTF-8 text file.

Highlight offsets (start_offset, end_offset) are character positions in the transcript
text. Times (start_ms, end_ms) are milliseconds from the start of the recording.

recording_url is the link a team saved to its own copy of an interview's recording.
archived_at is set when a retention rule archived the interview (read-only, hidden from lists).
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


def _emails(db: Session, ids) -> dict[uuid.UUID, User]:
    ids = {i for i in ids if i is not None}
    return {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


def _email(users: dict[uuid.UUID, User], uid) -> str | None:
    u = users.get(uid)
    return u.email if u else None


def _with_people(db: Session, project_id: uuid.UUID) -> tuple[list, list, list]:
    """Reports, decision notes and comments of a project, with who made them (emails) added for re-import."""
    rep = reports.export_rows(db, project_id)
    dec = decisions.export_rows(db, project_id)
    com = comments.export_rows(db, project_id)
    made = dict(db.execute(select(Report.id, Report.created_by).where(Report.project_id == project_id)).all())
    made |= dict(db.execute(select(Decision.id, Decision.created_by).where(Decision.project_id == project_id)).all())
    rows = db.execute(select(Comment.id, func.coalesce(Comment.author_name, User.name, User.email))
                      .outerjoin(User, User.id == Comment.author_id).where(Comment.project_id == project_id)).all()
    names = dict(rows)  # the name each comment shows, kept for a server where the writer has no account
    mentions: dict[uuid.UUID, list[uuid.UUID]] = {}
    if rows:
        for cid, uid in db.execute(select(CommentMention.comment_id, CommentMention.user_id)
                                   .where(CommentMention.comment_id.in_(list(names)))):
            mentions.setdefault(cid, []).append(uid)
    users = _emails(db, list(made.values()) + [u for us in mentions.values() for u in us])
    for r in rep:
        r["created_by"] = _email(users, made.get(r["id"]))
    for d in dec:
        d["created_by"] = _email(users, made.get(d["id"]))
    for c in com:
        c["author_name"] = names.get(c["id"])
        c["mentions"] = sorted(e for e in (_email(users, u) for u in mentions.get(c["id"], [])) if e)
    return rep, dec, com


def build_export(db: Session, ws: Workspace, who: User) -> tuple[bytes, list[Transcript]]:
    """The zip file's bytes, and the transcripts it contains (for the access log)."""
    when = datetime.now(timezone.utc)
    members = db.execute(select(WorkspaceMember, User).join(User, User.id == WorkspaceMember.user_id)
                         .where(WorkspaceMember.workspace_id == ws.id, User.service_workspace_id.is_(None))  # not service accounts
                         .order_by(WorkspaceMember.created_at)).all()
    projects = db.scalars(select(Project).where(Project.workspace_id == ws.id).order_by(Project.created_at)).all()
    tags = db.scalars(select(Tag).where(Tag.workspace_id == ws.id).order_by(Tag.name)).all()
    tag_by_id = {t.id: t for t in tags}
    counts = dict(db.execute(select(HighlightTag.tag_id, func.count()).where(HighlightTag.tag_id.in_(list(tag_by_id)))
                             .group_by(HighlightTag.tag_id)).all()) if tag_by_id else {}
    project_names = {p.id: p.name for p in projects}
    ai = db.get(WorkspaceAISettings, ws.id)
    project_people: dict[uuid.UUID, list[uuid.UUID]] = {}
    for pid, uid in db.execute(select(ProjectMember.project_id, ProjectMember.user_id)
                               .where(ProjectMember.project_id.in_(list(project_names)))
                               .order_by(ProjectMember.created_at)) if project_names else ():
        project_people.setdefault(pid, []).append(uid)
    project_roles: dict[uuid.UUID, list[tuple[uuid.UUID, str]]] = {}  # step 74
    for pid, uid, prole in db.execute(select(ProjectRole.project_id, ProjectRole.user_id, ProjectRole.role)
                                      .where(ProjectRole.project_id.in_(list(project_names)))
                                      .order_by(ProjectRole.created_at)) if project_names else ():
        project_roles.setdefault(pid, []).append((uid, prole))
    custom_roles = {c.id: c for c in db.scalars(select(CustomRole).where(CustomRole.workspace_id == ws.id)
                                                .order_by(CustomRole.created_at))}
    searches = db.scalars(select(SavedSearch).where(SavedSearch.workspace_id == ws.id)
                          .order_by(SavedSearch.created_at)).all()
    asked = dict(db.execute(select(CrossAnswer.id, CrossAnswer.asked_by).where(CrossAnswer.workspace_id == ws.id)).all())
    asked |= dict(db.execute(select(EvidenceCheck.id, EvidenceCheck.asked_by)
                             .where(EvidenceCheck.workspace_id == ws.id)).all())
    colls = db.scalars(select(Collection).where(Collection.workspace_id == ws.id).order_by(Collection.created_at)).all()
    coll_items: dict[uuid.UUID, list[uuid.UUID]] = {}
    for cid, hid in db.execute(select(CollectionItem.collection_id, CollectionItem.highlight_id)
                               .where(CollectionItem.collection_id.in_([c.id for c in colls]))
                               .order_by(CollectionItem.added_at)) if colls else ():
        coll_items.setdefault(cid, []).append(hid)
    team_note = db.get(AIInstructions, ws.id)
    templates = db.scalars(select(AIQuestionTemplate).where(AIQuestionTemplate.workspace_id == ws.id)
                           .order_by(AIQuestionTemplate.created_at)).all()
    users = _emails(db, list(asked.values()) + [s.user_id for s in searches] + [c.created_by for c in colls]
                    + [u for us in project_people.values() for u in us]
                    + [u for rs in project_roles.values() for u, _ in rs])

    buf = io.BytesIO()
    sums: dict[str, str] = {}
    all_transcripts: list[Transcript] = []
    index_projects = []
    n_highlights = n_comments = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        def put(name: str, data: str | bytes) -> None:
            data = data.encode("utf-8") if isinstance(data, str) else data
            sums[name] = hashlib.sha256(data).hexdigest()
            z.writestr(name, data)

        put("README.txt", README.format(name=ws.name, slug=ws.slug, when=when.strftime("%Y-%m-%d %H:%M"),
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
                put(f"{pdir}/{t_files[t.id]}", t.body)
            all_transcripts.extend(transcripts)
            rep, dec, com = _with_people(db, p.id)
            n_highlights += len(highlights)
            n_comments += len(com)
            put(f"{pdir}/project.json", _dump({
                "id": p.id, "name": p.name, "description": p.description, "private": p.private, "created_at": p.created_at,
                "members": [_email(users, u) for u in project_people.get(p.id, []) if _email(users, u)],
                "roles": [{"email": _email(users, u), "role": r} for u, r in project_roles.get(p.id, []) if _email(users, u)],
                "transcripts": [{"id": t.id, "title": t.title, "participant": t.participant,
                                 "interview_date": t.interview_date, "source": t.source, "source_ref": t.source_ref,
                                 "recording_url": t.recording_url, "archived_at": t.archived_at, "created_at": t.created_at, "file": t_files[t.id], "body": t.body,
                                 "segments": t.segments} for t in transcripts],
                "highlights": [{"id": h.id, "transcript_id": h.transcript_id, "text": h.text, "note": h.note,
                                "start_offset": h.start_offset, "end_offset": h.end_offset, "start_ms": h.start_ms,
                                "end_ms": h.end_ms, "recording_link": rec_link(h), "source": h.source, "source_ref": h.source_ref,
                                "created_at": h.created_at, "tags": [t.name for t in h.tags],
                                "tag_ids": [t.id for t in h.tags]} for h in highlights],
                "ai_results": [{"id": r.id, "kind": r.kind, "transcript_id": r.transcript_id, "question": r.question,
                                "result": r.result, "provider": r.provider, "model": r.model,
                                "created_at": r.created_at} for r in results],
                "reports": rep,
                "decisions": dec,
                "comments": com,
            }))
            put(f"{pdir}/highlights.csv", _csv(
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
        put("tags.csv", _csv(
            [[t.id, t.name, project_names.get(t.project_id, "") if t.project_id else "workspace", t.color,
              t.description, counts.get(t.id, 0)] for t in tags],
            ["id", "name", "scope", "color", "description", "highlight_count"]))
        cross_rows = cross.export_rows(db, ws)
        evidence_rows = evidence.export_rows(db, ws)
        for r in cross_rows + evidence_rows:
            r["asked_by"] = _email(users, asked.get(r["id"]))
        put("workspace.json", _dump({
            "format_version": FORMAT_VERSION, "exported_at": when, "exported_by": who.email,
            "workspace": {"id": ws.id, "name": ws.name, "slug": ws.slug, "created_at": ws.created_at},
            "members": [{"email": u.email, "name": u.name, "role": m.role, "paused_role": m.paused_role,
                         "custom_role": custom_roles[m.custom_role_id].name if m.custom_role_id in custom_roles else None,
                         "joined_at": m.created_at} for m, u in members],
            "custom_roles": [{"name": c.name, "permissions": c.permissions} for c in custom_roles.values()],
            "tags": [{"id": t.id, "name": t.name, "project_id": t.project_id, "color": t.color,
                      "description": t.description, "created_at": t.created_at,
                      "highlight_count": counts.get(t.id, 0)} for t in tags],
            "projects": index_projects,
            "saved_searches": [{"id": s.id, "owner": _email(users, s.user_id), "name": s.name,
                                "project_id": s.project_id, "params": s.params, "created_at": s.created_at,
                                "updated_at": s.updated_at} for s in searches],
            "report_templates": report_templates.export_rows(db, ws.id),
            "collections": [{"id": c.id, "name": c.name, "description": c.description,
                             "created_by": _email(users, c.created_by), "created_at": c.created_at,
                             "updated_at": c.updated_at, "highlight_ids": coll_items.get(c.id, [])} for c in colls],
            "ai_instructions": team_note.body if team_note else None,
            "question_templates": [{"question": t.question, "created_at": t.created_at} for t in templates],
            "cross_project_answers": cross_rows,
            "evidence_checks": evidence_rows,
            "ai_settings": ({"provider": ai.provider, "model": ai.model, "base_url": ai.base_url,
                             "api_version": ai.api_version, "key_saved": bool(ai.api_key_encrypted)}
                            if ai else None),
        }))
        z.writestr("manifest.json", _dump({
            "format_version": FORMAT_VERSION, "app": "vaundro", "exported_at": when,
            "counts": {"members": len(members), "projects": len(projects), "transcripts": len(all_transcripts),
                       "highlights": n_highlights, "tags": len(tags), "comments": n_comments,
                       "saved_searches": len(searches), "collections": len(colls)},
            "files": sums,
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
