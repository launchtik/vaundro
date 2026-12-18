"""Webhooks (app/webhooks.py, app/webhooks_web.py, master plan step 69): signed calls to an owner's address when an
interview is added, a highlight is tagged or a report is published."""
import base64
import hashlib
import hmac
import re
import socket
import time
import uuid

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app import webhooks
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, Project, WebhookDelivery, WebhookEndpoint
from tests.helpers import make_project
from tests.test_auth import add_member

PUBLIC = "93.184.216.34"


@pytest.fixture
def net(monkeypatch):
    """Names resolve without the network: *.internal.test and localhost are private, everything else public."""
    real = socket.getaddrinfo

    def fake(host, port, *a, **kw):
        if host in ("localhost", "127.0.0.1"):
            ip = "127.0.0.1"
        elif str(host).endswith(".internal.test"):
            ip = "10.1.2.3"
        elif host == "metadata.test":
            ip = "169.254.169.254"
        elif host == "mapped.test":
            ip = "::ffff:10.0.0.1"
        elif str(host).endswith(".test") or str(host).endswith(".example.com"):
            ip = PUBLIC
        else:
            return real(host, port, *a, **kw)
        fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(fam, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(webhooks.socket, "getaddrinfo", fake)
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("webhook-test-secret"))


@pytest.fixture
def sent(monkeypatch):
    """Messages 'sent', and the answer the fake receiver gives (status, problem)."""
    out = {"calls": [], "answer": (200, None)}

    def fake(url, secret, msg_id, payload):
        out["calls"].append({"url": url, "secret": secret, "id": msg_id, "payload": payload})
        return out["answer"]

    monkeypatch.setattr(webhooks, "_sender", lambda: fake)
    return out


def _add(client, slug, url="https://hooks.example.com/vaundro", events=None, **extra):
    data = {"url": url, "events": events or list(webhooks.EVENTS), **extra}
    return client.post(f"/w/{slug}/webhooks", data=data)


def _secret(page):
    return re.search(r"whsec_[A-Za-z0-9+/=]+", page).group(0)


def _ep(ws_id):
    with SessionLocal() as db:
        ep = db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.workspace_id == uuid.UUID(ws_id))
                        .order_by(WebhookEndpoint.created_at.desc())).first()
        db.expunge(ep)
        return ep


def _deliveries(ep_id, event=None):
    with SessionLocal() as db:
        q = select(WebhookDelivery).where(WebhookDelivery.endpoint_id == ep_id).order_by(WebhookDelivery.created_at)
        rows = [d for d in db.scalars(q) if event is None or d.event == event]
        for d in rows:
            db.expunge(d)
        return rows


def _run():
    with SessionLocal() as db:
        return webhooks.run_due(db)


def _interview(client, pid, body="We left because it was too expensive for us.", title="Call"):
    r = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": title, "participant": "Mina", "body": body,
                                                                     "allow_duplicate": True})
    assert r.status_code == 201, r.text
    return r.json()["id"]


# --- signing --------------------------------------------------------------------------------------------------------

def test_signature_is_standard_webhooks():
    secret = webhooks.new_secret()
    body = b'{"type":"ping"}'
    ts = int(time.time())
    sig = webhooks.sign(secret, "msg_1", ts, body)
    key = base64.b64decode(secret[len("whsec_"):])
    want = base64.b64encode(hmac.new(key, f"msg_1.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    assert sig == "v1," + want
    headers = {"webhook-id": "msg_1", "webhook-timestamp": str(ts), "webhook-signature": sig}
    assert webhooks.verify(secret, headers, body)
    assert not webhooks.verify(secret, headers, body + b" ")
    assert not webhooks.verify(webhooks.new_secret(), headers, body)
    assert not webhooks.verify(secret, {**headers, "webhook-timestamp": str(ts - 3600)}, body)


def test_post_sends_signed_headers_to_the_checked_address(net, monkeypatch):
    seen = {}

    class Conn:
        def __init__(self, host, port, ip, **kw):
            seen.update(host=host, port=port, ip=ip)
            self.headers = {}

        def putrequest(self, method, path, **kw):
            seen.update(method=method, path=path)

        def putheader(self, k, v):
            self.headers[k] = v

        def endheaders(self, body):
            seen.update(headers=self.headers, body=body)

        def getresponse(self):
            class R:
                status = 204

                def read(self, n):
                    return b""
            return R()

        def close(self):
            pass

    monkeypatch.setattr(webhooks, "_PinnedHTTPS", Conn)
    secret = webhooks.new_secret()
    status, problem = webhooks.post("https://hooks.example.com/in?x=1", secret, "evt_1", {"type": "ping", "a": 1})
    assert (status, problem) == (204, None)
    assert seen["ip"] == PUBLIC and seen["host"] == "hooks.example.com" and seen["path"] == "/in?x=1"
    h = seen["headers"]
    assert h["X-Vaundro-Event"] == "ping" and h["webhook-id"] == "evt_1"
    assert webhooks.verify(secret, h, seen["body"])


@pytest.mark.parametrize("url", ["http://hooks.example.com/x", "https://inside.internal.test/x", "https://localhost/x",
                                 "https://metadata.test/latest", "https://mapped.test/x", "https://127.0.0.1/x",
                                 "ftp://hooks.example.com", "https://user:pw@hooks.example.com/x", "not a url"])
def test_internal_and_odd_addresses_are_refused(net, url):
    with pytest.raises(webhooks.WebhookError):
        webhooks.check_url(url)
        webhooks.check_reachable(url)


def test_post_gives_up_on_an_answer_that_never_ends(net, monkeypatch):
    # a server that sends one byte at a time stays under the per-read timeout: the whole post has a limit too
    import socketserver
    import threading

    class Slow(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.recv(65536)
            for _ in range(50):
                try:
                    self.request.sendall(b"H")
                except OSError:
                    return
                time.sleep(0.1)

    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(webhooks, "resolve", lambda host, port: ["127.0.0.1"])
    monkeypatch.setattr(webhooks, "TOTAL_TIMEOUT", 0.5)
    try:
        started = time.monotonic()
        status, problem = webhooks.post(f"http://slow.example.com:{srv.server_address[1]}/x", webhooks.new_secret(),
                                        "e", {"type": "ping"})
        assert time.monotonic() - started < 3
        assert status is None and "No whole answer within" in problem
    finally:
        srv.shutdown()


def test_post_checks_the_address_again_before_sending(net, monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("must not connect")
    monkeypatch.setattr(webhooks, "_PinnedHTTPS", boom)
    status, problem = webhooks.post("https://moved.internal.test/x", webhooks.new_secret(), "e", {"type": "ping"})
    assert status is None and "private" in problem


def test_private_addresses_allowed_when_the_server_says_so(net, monkeypatch):
    monkeypatch.setattr(get_settings(), "webhook_allow_private_urls", True)
    assert webhooks.check_url("http://n8n.internal.test/hook")
    webhooks.check_reachable("http://n8n.internal.test/hook")


# --- pages ----------------------------------------------------------------------------------------------------------

def test_add_shows_secret_once_and_is_logged(client, net, sent):
    ws, _ = make_project(client, "Hooks")
    r = _add(client, ws["slug"], description="Zapier", include_quotes="on")
    assert r.status_code == 200 and "Webhook address added" in r.text
    secret = _secret(r.text)
    ep = _ep(ws["id"])
    assert ep.include_quotes and not ep.include_private and ep.description == "Zapier"
    assert secret not in ep.secret_enc and webhooks.decrypt(ep.secret_enc) == secret
    page = client.get(f"/w/{ws['slug']}/webhooks/{ep.id}").text
    assert "whsec_" not in page
    assert client.get(f"/w/{ws['slug']}/webhooks").status_code == 200
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
    assert "webhook.created" in actions


def test_refused_address_shows_why(client, net):
    ws, _ = make_project(client, "Hooks refused")
    r = _add(client, ws["slug"], url="https://inside.internal.test/hook")
    assert r.status_code == 200 and "private or internal" in r.text
    with SessionLocal() as db:
        assert not db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.workspace_id == uuid.UUID(ws["id"]))).all()


def test_owners_only(client, net, new_client):
    ws, _ = make_project(client, "Hooks roles")
    other = new_client()
    add_member(client, ws, other.email, "editor")
    assert other.get(f"/w/{ws['slug']}/webhooks").status_code == 403
    assert _add(other, ws["slug"]).status_code == 403
    stranger = new_client()
    assert stranger.get(f"/w/{ws['slug']}/webhooks").status_code == 404


def test_events_are_queued_with_the_change_and_sent(client, net, sent):
    ws, proj = make_project(client, "Hooks events")
    _add(client, ws["slug"])
    ep = _ep(ws["id"])
    tid = _interview(client, proj["id"])
    [d] = _deliveries(ep.id, "interview.added")
    p = d.payload
    assert p["type"] == "interview.added" and p["workspace"]["slug"] == ws["slug"]
    assert p["data"]["interview"]["id"] == tid and p["data"]["interview"]["participant"] == "Mina"
    assert "body" not in str(p) and "too expensive" not in str(p)  # never interview text

    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Pricing"}).json()["id"]
    body = "We left because it was too expensive for us."
    s = body.index("too expensive")
    r = client.post(f"/api/v1/projects/{proj['id']}/highlights",
                    json={"transcript_id": tid, "start_offset": s, "end_offset": s + 13, "tag_ids": [tag]})
    assert r.status_code == 201, r.text
    [t] = _deliveries(ep.id, "highlight.tagged")
    assert t.payload["data"]["tag"] == {"id": tag, "name": "Pricing"}
    assert t.payload["data"]["by_rule"] is False
    assert "text" not in t.payload["data"]["highlight"]

    assert _run() >= 2
    assert {c["payload"]["type"] for c in sent["calls"]} >= {"interview.added", "highlight.tagged"}
    assert all(c["url"] == "https://hooks.example.com/vaundro" for c in sent["calls"])
    assert all(d.status == "sent" for d in _deliveries(ep.id))


def test_quotes_only_when_ticked(client, net, sent):
    ws, proj = make_project(client, "Hooks quotes")
    _add(client, ws["slug"], events=["highlight.tagged"])
    ep = _ep(ws["id"])
    tid = _interview(client, proj["id"])
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Pricing"}).json()["id"]
    client.post(f"/api/v1/projects/{proj['id']}/highlights",
                json={"transcript_id": tid, "start_offset": 0, "end_offset": 7, "tag_ids": [tag]})
    [t] = _deliveries(ep.id)
    assert "text" not in t.payload["data"]["highlight"]
    assert not _deliveries(ep.id, "interview.added")  # not subscribed


def test_private_projects_only_when_ticked(client, net, sent):
    ws, proj = make_project(client, "Hooks private")
    _add(client, ws["slug"], events=["interview.added"])
    ep = _ep(ws["id"])
    with SessionLocal() as db:
        db.get(Project, uuid.UUID(proj["id"])).private = True
        db.commit()
    _interview(client, proj["id"])
    assert not _deliveries(ep.id)
    client.post(f"/w/{ws['slug']}/webhooks/{ep.id}/edit",
                data={"url": ep.url, "events": ["interview.added"], "include_private": "on"})
    _interview(client, proj["id"], title="Second")
    assert len(_deliveries(ep.id)) == 1


def test_retries_then_turns_off(client, net, sent, monkeypatch):
    ws, proj = make_project(client, "Hooks failing")
    _add(client, ws["slug"], events=["interview.added"])
    ep = _ep(ws["id"])
    monkeypatch.setattr(webhooks, "DISABLE_AFTER", 2)
    monkeypatch.setattr(webhooks, "RETRY_AFTER", (0,))
    sent["answer"] = (500, "Answered 500.")
    _interview(client, proj["id"])
    _run()
    [d] = _deliveries(ep.id)
    assert d.status == "pending" and d.attempts == 1 and d.last_status == 500
    _run()
    [d] = _deliveries(ep.id)
    assert d.status == "failed" and d.attempts == 2
    _interview(client, proj["id"], title="Again")
    _run(), _run()
    off = _ep(ws["id"])
    assert not off.enabled and "Turned off" in off.disabled_reason
    _interview(client, proj["id"], title="While off")
    assert len(_deliveries(ep.id)) == 2  # nothing queued while off
    page = client.get(f"/w/{ws['slug']}/webhooks/{ep.id}").text
    assert "Turned off" in page

    # resend a failed one after turning on again
    sent["answer"] = (200, None)
    assert client.post(f"/w/{ws['slug']}/webhooks/{ep.id}/on").status_code == 200
    on = _ep(ws["id"])
    assert on.enabled and on.failed_in_a_row == 0 and on.disabled_reason is None
    first = _deliveries(ep.id)[0]
    client.post(f"/w/{ws['slug']}/webhooks/{ep.id}/deliveries/{first.id}/resend")
    _run()
    assert _deliveries(ep.id)[0].status == "sent"


def test_test_button_rotate_off_and_delete(client, net, sent):
    ws, _ = make_project(client, "Hooks buttons")
    first = _secret(_add(client, ws["slug"]).text)
    ep = _ep(ws["id"])
    r = client.post(f"/w/{ws['slug']}/webhooks/{ep.id}/test")
    assert "Test sent" in r.text
    assert sent["calls"][-1]["payload"]["type"] == "ping" and sent["calls"][-1]["secret"] == first
    sent["answer"] = (None, "No answer within 10 seconds.")
    assert "get through" in client.post(f"/w/{ws['slug']}/webhooks/{ep.id}/test").text
    assert _ep(ws["id"]).failed_in_a_row == 0  # tests don't count

    second = _secret(client.post(f"/w/{ws['slug']}/webhooks/{ep.id}/rotate").text)
    assert second != first and webhooks.decrypt(_ep(ws["id"]).secret_enc) == second

    client.post(f"/w/{ws['slug']}/webhooks/{ep.id}/off")
    assert not _ep(ws["id"]).enabled
    client.post(f"/w/{ws['slug']}/webhooks/{ep.id}/delete")
    with SessionLocal() as db:
        assert db.get(WebhookEndpoint, ep.id) is None
        assert not db.scalars(select(WebhookDelivery).where(WebhookDelivery.endpoint_id == ep.id)).all()
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
    assert {"webhook.test_sent", "webhook.secret_replaced", "webhook.turned_off", "webhook.deleted"} <= actions


def test_report_published(client, net, sent):
    ws, proj = make_project(client, "Hooks reports")
    _add(client, ws["slug"], events=["report.published"])
    ep = _ep(ws["id"])
    r = client.post(f"/p/{proj['id']}/reports", data={"title": "Pricing findings"}, follow_redirects=False)
    assert r.status_code == 303, r.text
    rid = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)
    from app.models import ReportVersion

    def versions():
        with SessionLocal() as db:
            return len(db.scalars(select(ReportVersion).where(ReportVersion.report_id == uuid.UUID(rid))).all())
    before = versions()
    assert client.post(f"/p/{proj['id']}/r/{rid}/publish", data={"published": "on"}).status_code == 200
    [d] = _deliveries(ep.id)
    assert d.payload["data"]["report"]["id"] == rid and d.payload["data"]["report"]["published_at"]
    assert "Published" in client.get(f"/p/{proj['id']}/r/{rid}").text
    client.post(f"/p/{proj['id']}/r/{rid}/publish", data={"published": "off"})
    assert len(_deliveries(ep.id)) == 1
    assert versions() == before  # publishing isn't an edit
