"""Tagging rules (app/tag_rules.py, app/tag_rules_web.py, master plan step 70a): phrases that tag new highlights,
with no AI call."""
import uuid

import pytest
from sqlalchemy import select

from app import tag_rules
from app.db import SessionLocal
from app.models import AuditEvent, Highlight, Project, Tag, TagRule
from tests.helpers import make_project
from tests.test_auth import add_member

BODY = ("Mina: Honestly it was too expensive for our team.\n"
        "Interviewer: What about setup?\n"
        "Mina: Setup was fine. The PRICE felt priceless in a bad way.\n")


def _tag(client, ws, name="Pricing"):
    r = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": name})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def _interview(client, pid, body=BODY, title="Call"):
    r = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": title, "participant": "Mina", "body": body})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _hl(client, pid, tid, phrase, body=BODY, tags=()):
    s = body.index(phrase)
    r = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": tid, "start_offset": s, "end_offset": s + len(phrase), "tag_ids": list(tags)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _tags_of(hid):
    with SessionLocal() as db:
        return {t.name for t in db.get(Highlight, uuid.UUID(hid)).tags}


def _rule(client, ws, tag, phrases="too expensive\nprice", new_interviews=False, action="add"):
    data = {"tag_id": tag, "phrases": phrases, "action": action}
    if new_interviews:
        data["new_interviews"] = "on"
    return client.post(f"/w/{ws['slug']}/tag-rules", data=data)


def _rules(ws):
    with SessionLocal() as db:
        rows = db.scalars(select(TagRule).where(TagRule.workspace_id == uuid.UUID(ws["id"]))).all()
        for r in rows:
            db.expunge(r)
        return rows


# --- matching --------------------------------------------------------------------------------------------------------

def test_parse_and_match():
    assert tag_rules.parse_phrases("  too   expensive \n\nPrice\nprice\n") == ["too expensive", "Price"]
    with pytest.raises(tag_rules.RuleError):
        tag_rules.parse_phrases("\n \n")
    with pytest.raises(tag_rules.RuleError):
        tag_rules.parse_phrases("?!")
    with pytest.raises(tag_rules.RuleError):
        tag_rules.parse_phrases("\n".join(f"p{i}" for i in range(31)))
    pat = tag_rules.pattern(["too expensive", "price", "don't like"])
    assert tag_rules.matches(pat, "It was TOO   expensive.")
    assert tag_rules.matches(pat, "the price is high")
    assert tag_rules.matches(pat, "I don\u2019t like it")
    assert not tag_rules.matches(pat, "priceless")
    assert not tag_rules.matches(pat, "expensive")


def test_sentences_skip_speaker_labels():
    out = [BODY[s:e] for s, e in tag_rules.sentences(BODY)]
    assert out[0] == "Honestly it was too expensive for our team."
    assert "Mina:" not in " ".join(out)
    assert "The PRICE felt priceless in a bad way." in out


# --- rules at work ---------------------------------------------------------------------------------------------------

def test_rule_tags_new_highlights_only(client):
    ws, proj = make_project(client, "Rules")
    tag = _tag(client, ws)
    tid = _interview(client, proj["id"])
    before = _hl(client, proj["id"], tid, "too expensive for our team")
    r = _rule(client, ws, tag)
    assert r.status_code == 200 and "Rule added" in r.text
    assert _tags_of(before) == set()  # existing highlights are left alone
    after = _hl(client, proj["id"], tid, "it was too expensive")
    assert _tags_of(after) == {"Pricing"}
    other = _hl(client, proj["id"], tid, "Setup was fine")
    assert _tags_of(other) == set()
    [rule] = _rules(ws)
    assert rule.tagged_count == 1
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
    assert "tag_rule.created" in actions


def test_preview_changes_nothing_then_apply_existing(client):
    ws, proj = make_project(client, "Rules preview")
    tag = _tag(client, ws)
    tid = _interview(client, proj["id"])
    old = _hl(client, proj["id"], tid, "too expensive for our team")
    _hl(client, proj["id"], tid, "Setup was fine")
    r = _rule(client, ws, tag, action="preview")
    assert r.status_code == 200
    assert "<strong>1</strong> of 2 existing highlights" in r.text and "too expensive for our team" in r.text
    assert not _rules(ws) and _tags_of(old) == set()

    _rule(client, ws, tag)
    [rule] = _rules(ws)
    page = client.post(f"/w/{ws['slug']}/tag-rules/{rule.id}/preview").text
    assert "<strong>1</strong> of 2" in page
    r = client.post(f"/w/{ws['slug']}/tag-rules/{rule.id}/apply")
    assert "Tagged 1 existing highlight Pricing" in r.text
    assert _tags_of(old) == {"Pricing"}
    assert "No existing highlights needed" in client.post(f"/w/{ws['slug']}/tag-rules/{rule.id}/apply").text
    with SessionLocal() as db:
        ev = db.scalars(select(AuditEvent).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]),
                                                 AuditEvent.action == "tag_rule.applied")).first()
    assert ev is not None


def test_new_interviews_get_highlights_when_ticked(client):
    ws, proj = make_project(client, "Rules interviews")
    tag = _tag(client, ws)
    _rule(client, ws, tag, phrases="too expensive\nprice", new_interviews=True)
    tid = _interview(client, proj["id"])
    with SessionLocal() as db:
        hs = db.scalars(select(Highlight).where(Highlight.transcript_id == uuid.UUID(tid))
                        .order_by(Highlight.start_offset)).all()
        assert [h.text for h in hs] == ["Honestly it was too expensive for our team.",
                                        "The PRICE felt priceless in a bad way."]
        assert all(h.source == "rule" and [t.name for t in h.tags] == ["Pricing"] for h in hs)
        body = db.get(__import__("app.models", fromlist=["Transcript"]).Transcript, uuid.UUID(tid)).body
        assert all(body[h.start_offset:h.end_offset] == h.text for h in hs)


def test_project_tag_rule_stays_in_its_project(client):
    ws, proj = make_project(client, "Rules scope")
    other = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Other"}).json()
    with SessionLocal() as db:
        local = Tag(workspace_id=uuid.UUID(ws["id"]), project_id=uuid.UUID(proj["id"]), name="Local")
        db.add(local)
        db.commit()
    _rule(client, ws, str(local.id), phrases="too expensive")
    t1, t2 = _interview(client, proj["id"]), _interview(client, other["id"])
    assert _tags_of(_hl(client, proj["id"], t1, "too expensive")) == {"Local"}
    assert _tags_of(_hl(client, other["id"], t2, "too expensive")) == set()


def test_off_edit_delete_and_roles(client, new_client):
    ws, proj = make_project(client, "Rules roles")
    tag = _tag(client, ws)
    _rule(client, ws, tag, phrases="too expensive")
    [rule] = _rules(ws)
    viewer, editor = new_client(), new_client()
    add_member(client, ws, viewer.email, "viewer")
    add_member(client, ws, editor.email, "editor")
    assert "too expensive" in viewer.get(f"/w/{ws['slug']}/tag-rules").text
    assert "Add a rule" not in viewer.get(f"/w/{ws['slug']}/tag-rules").text
    assert viewer.post(f"/w/{ws['slug']}/tag-rules/{rule.id}/off").status_code == 403
    assert _rule(viewer, ws, tag).status_code == 403
    assert new_client().get(f"/w/{ws['slug']}/tag-rules").status_code == 404

    editor.post(f"/w/{ws['slug']}/tag-rules/{rule.id}/off")
    assert not _rules(ws)[0].enabled
    tid = _interview(client, proj["id"])
    assert _tags_of(_hl(client, proj["id"], tid, "too expensive")) == set()  # off: does nothing
    editor.post(f"/w/{ws['slug']}/tag-rules/{rule.id}/on")
    editor.post(f"/w/{ws['slug']}/tag-rules/{rule.id}/edit", data={"phrases": "setup\ntoo expensive"})
    assert _rules(ws)[0].phrases == ["setup", "too expensive"]
    assert _tags_of(_hl(client, proj["id"], tid, "Setup was fine")) == {"Pricing"}
    editor.post(f"/w/{ws['slug']}/tag-rules/{rule.id}/delete")
    assert not _rules(ws)
    with SessionLocal() as db:
        assert db.get(Tag, uuid.UUID(tag)) is not None
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
    assert {"tag_rule.turned_off", "tag_rule.turned_on", "tag_rule.changed", "tag_rule.deleted"} <= actions


def test_rule_tag_reaches_webhook_marked_by_rule(client, monkeypatch):
    from tests.test_webhooks import _add, _deliveries, _ep, net  # noqa: F401
    from app import webhooks
    import socket
    from pydantic import SecretStr
    from app.config import get_settings

    monkeypatch.setattr(webhooks.socket, "getaddrinfo",
                        lambda h, p, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", p))])
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("rules-webhook-secret"))
    ws, proj = make_project(client, "Rules and hooks")
    tag = _tag(client, ws)
    _rule(client, ws, tag, phrases="too expensive")
    _add(client, ws["slug"], events=["highlight.tagged"])
    ep = _ep(ws["id"])
    tid = _interview(client, proj["id"])
    _hl(client, proj["id"], tid, "too expensive")
    [d] = _deliveries(ep.id)
    assert d.payload["data"]["by_rule"] is True and d.payload["data"]["tag"]["name"] == "Pricing"


# --- plans -----------------------------------------------------------------------------------------------------------

from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: E402,F401
from tests.test_plan_features import end_plan  # noqa: E402


def test_starter_keeps_rules_and_webhooks_but_runs_neither(client, hosted, monkeypatch):  # noqa: F811
    from pydantic import SecretStr
    from app import webhooks
    from app.config import get_settings
    from app.models import WebhookDelivery, WebhookEndpoint
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("plan-secret"))
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Starter study"}).json()["id"]
    tag = _tag(client, ws)
    with SessionLocal() as db:  # made while on a bigger plan
        rule = TagRule(workspace_id=uuid.UUID(ws["id"]), tag_id=uuid.UUID(tag), phrases=["too expensive"])
        ep = WebhookEndpoint(workspace_id=uuid.UUID(ws["id"]), url="https://hooks.example.com/x",
                             events=list(webhooks.EVENTS), secret_enc=webhooks.encrypt(webhooks.new_secret()))
        db.add_all([rule, ep])
        db.commit()
        rule_id, ep_id = rule.id, ep.id

    tid = _interview(client, pid)
    assert _tags_of(_hl(client, pid, tid, "too expensive")) == set()
    with SessionLocal() as db:
        assert not db.scalars(select(WebhookDelivery).where(WebhookDelivery.endpoint_id == ep_id)).all()

    page = client.get(f"/w/{ws['slug']}/tag-rules").text
    assert "too expensive" in page and "Add a rule" not in page
    r = client.post(f"/w/{ws['slug']}/tag-rules", data={"tag_id": tag, "phrases": "x", "action": "add"},
                    follow_redirects=False)
    assert r.status_code == 303 and "Not" in r.headers["location"]
    assert len(_rules(ws)) == 1
    assert client.get(f"/w/{ws['slug']}/webhooks").status_code == 200
    r = client.post(f"/w/{ws['slug']}/webhooks/{ep_id}/test", follow_redirects=False)
    assert r.status_code == 303 and "Not" in r.headers["location"]

    client.post(f"/w/{ws['slug']}/tag-rules/{rule_id}/off")
    client.post(f"/w/{ws['slug']}/webhooks/{ep_id}/off")
    with SessionLocal() as db:
        assert not db.get(TagRule, rule_id).enabled and not db.get(WebhookEndpoint, ep_id).enabled
    client.post(f"/w/{ws['slug']}/tag-rules/{rule_id}/delete")
    client.post(f"/w/{ws['slug']}/webhooks/{ep_id}/delete")
    with SessionLocal() as db:
        assert db.get(TagRule, rule_id) is None and db.get(WebhookEndpoint, ep_id) is None
    end_plan(client, ws["id"], sid, "starter")


def test_team_plan_runs_rules(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Team study"}).json()["id"]
    tag = _tag(client, ws)
    assert "Rule added" in _rule(client, ws, tag, phrases="too expensive").text
    tid = _interview(client, pid)
    assert _tags_of(_hl(client, pid, tid, "too expensive")) == {"Pricing"}
    end_plan(client, ws["id"], sid, "team")


def test_private_projects_stay_out_of_the_count_and_their_rules(client, new_client):
    ws, proj = make_project(client, "Rules private")
    secret = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Secret"}).json()
    assert client.post(f"/p/{secret['id']}/private").status_code in (200, 303)
    tag = _tag(client, ws)
    _rule(client, ws, tag, phrases="too expensive")
    tid = _interview(client, secret["id"])
    assert _tags_of(_hl(client, secret["id"], tid, "too expensive")) == {"Pricing"}  # it still tags there
    assert _rules(ws)[0].tagged_count == 0  # but others can't learn from the count that it matched
    with SessionLocal() as db:
        local = Tag(workspace_id=uuid.UUID(ws["id"]), project_id=uuid.UUID(secret["id"]), name="Secret tag")
        db.add(local)
        db.commit()
    _rule(client, ws, str(local.id), phrases="setup")
    rule = next(r for r in _rules(ws) if r.tag_id == local.id)
    editor = new_client()
    add_member(client, ws, editor.email, "editor")
    r = editor.post(f"/w/{ws['slug']}/tag-rules/{rule.id}/edit", data={"phrases": "anything"})
    assert r.status_code == 404
    assert next(r for r in _rules(ws) if r.tag_id == local.id).phrases == ["setup"]
