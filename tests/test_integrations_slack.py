"""Slack notifications (app/integrations/slack.py, master plan step 71a). Slack is never called: the sender is faked."""
import uuid

import pytest
from sqlalchemy import select

from app import webhooks
from app.config import get_settings
from app.db import SessionLocal
from app.integrations import slack
from app.models import AuditEvent, Project, WebhookEndpoint
from tests.helpers import make_project
from tests.test_automations import highlight, save, tag
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_webhooks import _interview, _run, net  # noqa: F401

HOOK = "https://hooks.slack.com/services/T000/B000/abcdefSECRET"


@pytest.fixture
def posted(monkeypatch, net):  # noqa: F811
    inner = webhooks.socket.getaddrinfo
    monkeypatch.setattr(webhooks.socket, "getaddrinfo",
                        lambda host, *a, **kw: inner("hooks.example.com" if host == slack.HOST else host, *a, **kw))
    out = {"calls": [], "answer": (200, None)}

    def fake(url, msg):
        out["calls"].append({"url": url, "msg": msg})
        return out["answer"]

    monkeypatch.setattr(slack, "_sender", lambda: fake)
    monkeypatch.setattr(get_settings(), "base_url", "https://app.example.com")
    return out


def _add(client, slug, url=HOOK, events=("interview.added", "highlight.tagged", "report.published"), **extra):
    return client.post(f"/w/{slug}/integrations/slack", data={"url": url, "events": list(events), **extra},
                       follow_redirects=False)


def _conn(ws_id):
    with SessionLocal() as db:
        ep = db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.workspace_id == uuid.UUID(ws_id),
                                                      WebhookEndpoint.kind == "slack")).first()
        db.expunge(ep)
        return ep


@pytest.mark.parametrize("url", ["https://hooks.example.com/services/x", "http://hooks.slack.com/services/x",
                                 "https://hooks.slack.com/other/x", "https://hooks.slack.com.evil.test/services/x",
                                 "https://u:p@hooks.slack.com/services/x", "https://hooks.slack.com:8443/services/x"])
def test_only_slack_incoming_webhooks(url):
    with pytest.raises(webhooks.WebhookError):
        slack.check_url(url)


def test_add_keeps_the_address_secret_and_posts_events(client, net, posted):
    ws, proj = make_project(client, "Slack")
    r = _add(client, ws["slug"], description="#research")
    assert r.status_code == 303
    ep = _conn(ws["id"])
    assert "SECRET" not in ep.url and "SECRET" not in ep.secret_enc and ep.url.endswith("CRET")
    page = client.get(f"/w/{ws['slug']}/integrations").text
    assert "#research" in page and "abcdefSECRET" not in page
    # A Slack connection is not a webhook: it doesn't show on, or open from, the webhooks pages.
    assert client.get(f"/w/{ws['slug']}/webhooks/{ep.id}").status_code == 404
    assert "#research" not in client.get(f"/w/{ws['slug']}/webhooks").text

    _interview(client, proj["id"], title="Call with <Mina> & co")
    _run()
    assert len(posted["calls"]) == 1
    call = posted["calls"][0]
    assert call["url"] == HOOK
    text = call["msg"]["text"]
    assert text.startswith("New interview in <https://app.example.com/p/")
    assert "Call with &lt;Mina&gt; &amp; co" in text and "too expensive" not in text

    assert client.post(f"/w/{ws['slug']}/integrations/slack/{ep.id}/test", follow_redirects=False).status_code == 303
    assert "connected" in posted["calls"][-1]["msg"]["text"]
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
    assert {"integration.slack_added", "integration.slack_test"} <= actions


def test_quotes_only_when_ticked_and_private_projects_left_out(client, net, posted):
    ws, proj = make_project(client, "Slack quotes")
    pid = proj["id"]
    t = tag(client, ws, "Pricing")
    _add(client, ws["slug"], events=("highlight.tagged",))
    tid = _interview(client, pid, body="Mina: The price was a shock for our team. We almost left.\n")
    highlight(client, pid, tid, [t])
    _run()
    assert "Highlight tagged *Pricing*" in posted["calls"][-1]["msg"]["text"]
    assert "shock" not in posted["calls"][-1]["msg"]["text"]

    with SessionLocal() as db:
        ep = db.get(WebhookEndpoint, _conn(ws["id"]).id)
        ep.include_quotes = True
        db.commit()
    highlight(client, pid, tid, [t])
    _run()
    assert "\n>The price was a shock" in posted["calls"][-1]["msg"]["text"]

    with SessionLocal() as db:
        db.get(Project, uuid.UUID(pid)).private = True
        db.commit()
    n = len(posted["calls"])
    highlight(client, pid, tid, [t])
    _run()
    assert len(posted["calls"]) == n


def test_urgent_automation_posts(client, net, posted):
    ws, proj = make_project(client, "Slack urgent")
    urgent = tag(client, ws, "Urgent")
    assert save(client, ws, urgent_on=True, urgent_tag_id=urgent).status_code == 303
    _add(client, ws["slug"], events=("automation.urgent",))
    tid = _interview(client, proj["id"], body="Mina: The price was a shock for our team. We almost left.\n")
    highlight(client, proj["id"], tid, [urgent])
    _run()
    assert [c["msg"]["text"].split(" *")[0] for c in posted["calls"]] == ["Urgent highlight"]


def test_owners_only(client, net, new_client):
    ws, _ = make_project(client, "Slack owners")
    from tests.test_auth import add_member
    other = new_client()
    add_member(client, ws, other.email, "editor")
    assert other.get(f"/w/{ws['slug']}/integrations").status_code == 403
    assert _add(other, ws["slug"]).status_code == 403
    assert new_client().get(f"/w/{ws['slug']}/integrations").status_code == 404


def test_the_plan_gate(client, hosted, net, posted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    assert "Team and Business" in client.get(f"/w/{ws['slug']}/integrations").text
    assert "Not%20saved" in _add(client, ws["slug"]).headers["location"]
    with SessionLocal() as db:
        assert slack.connections(db, uuid.UUID(ws["id"])) == []
    put_on_plan(client, ws["id"], plan="team", sid=sid)
    assert _add(client, ws["slug"]).status_code == 303
    ep = _conn(ws["id"])
    # off the plan, nothing is posted, but the owner can still turn it off and remove it
    from datetime import datetime, timedelta, timezone
    put_on_plan(client, ws["id"], plan="starter", sid=sid, modified=datetime.now(timezone.utc) + timedelta(seconds=5))
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P"}).json()
    _interview(client, proj["id"])
    _run()
    assert posted["calls"] == []
    assert client.post(f"/w/{ws['slug']}/integrations/slack/{ep.id}/off", follow_redirects=False).status_code == 303
    assert client.post(f"/w/{ws['slug']}/integrations/slack/{ep.id}/delete", follow_redirects=False).status_code == 303
