"""Webhooks (master plan step 69): Vaundro calls a customer's HTTPS address when something happens in a workspace.

Events
    interview.added   a transcript was added to a project (pasted, uploaded, imported or transcribed)
    highlight.tagged  a tag was put on a highlight (by a person, an import, or a tagging rule)
    report.published  an editor marked a report published
    ping              the "Send a test" button

Payloads carry ids, names and links, never interview text. Highlight quotes go out only when the owner ticked
"Include highlight quotes" for that address. Events from private projects go out only when the owner ticked that
too. A report's text never goes out: the payload links to it.

Signing follows Standard Webhooks (https://www.standardwebhooks.com): headers ``webhook-id``,
``webhook-timestamp`` and ``webhook-signature: v1,<base64 HMAC-SHA256 of "id.timestamp.body">``, keyed with the
bytes of the secret after ``whsec_``. The secret is shown to the owner once, when the address is added or the
secret replaced, and is stored encrypted with SECRET_KEY.

Delivery: events are written to ``webhook_deliveries`` in the same transaction as the change (an outbox), and a
thread in the app (``start_background``) sends what's due. A delivery that doesn't get a 2xx answer in
TIMEOUT seconds is tried again after RETRY_AFTER (about 4 days in all), then marked failed. After
DISABLE_AFTER deliveries in a row fail for good, the address is turned off and the owners see why on its page.
Redirects are never followed.

Addresses: https only, and never a private, loopback, link-local or otherwise internal address, checked when saved
and again just before every send, against the very address the connection is made to (so a name that later
points inside the network is caught). WEBHOOK_ALLOW_PRIVATE_URLS lets a self-hosted server send to its own network,
over http too.

Plans: the "webhooks" feature (Team, Business, every self-hosted install). When a plan no longer includes it,
nothing is deleted: addresses stay, no new events are queued, and owners can still turn addresses off or remove
them. Owners only: the activity log records every change.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import ipaddress
import itertools
import json
import logging
import secrets
import socket
import ssl
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from sqlalchemy import event as sa_event, inspect, select, text, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (Highlight, Project, Report, Tag, Transcript, WebhookDelivery, WebhookEndpoint, Workspace)

log = logging.getLogger("vaundro.webhooks")

FEATURE = "webhooks"
EVENTS = {
    "interview.added": "An interview is added",
    "highlight.tagged": "A highlight is tagged",
    "report.published": "A report is published",
    "audit.event": "An activity log entry is made (audit streaming)",
}
MAX_ENDPOINTS = 10
TIMEOUT = 10
TOTAL_TIMEOUT = 2 * TIMEOUT  # TIMEOUT is per read: a server answering a byte at a time would hold on for hours
RETRY_AFTER = (60, 300, 1800, 7200, 21600, 86400, 172800)  # seconds before tries 2..8
DISABLE_AFTER = 10
KEEP_DAYS = 30
MAX_EVENTS_PER_COMMIT = 2000  # a big import still notifies, but can't fill the outbox without end
PURPOSE = b"vaundro-webhook-secret:"
USER_AGENT = "Vaundro-Webhooks/1"


class WebhookError(ValueError):
    """Something an owner asked for that can't be done; the message says why."""


def now() -> datetime:
    return datetime.now(timezone.utc)


# --- addresses ----------------------------------------------------------------------------------------------------

def private_allowed() -> bool:
    return bool(get_settings().webhook_allow_private_urls)


def _is_public(ip) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_url(url: str) -> str:
    """The address tidied, or WebhookError. Doesn't look the name up (see ``resolve``)."""
    url = (url or "").strip()
    if not url:
        raise WebhookError("Enter the address to send events to.")
    if len(url) > 500:
        raise WebhookError("That address is too long.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise WebhookError("That isn't a valid web address.")
    schemes = ("https", "http") if private_allowed() else ("https",)
    if parts.scheme not in schemes or not parts.hostname:
        raise WebhookError("The address must start with https:// and name a server.")
    if parts.username or parts.password:
        raise WebhookError("Leave the user name and password out of the address. Check the signature instead.")
    if parts.fragment:
        raise WebhookError("The address can't have a # part.")
    if port is not None and not 1 <= port <= 65535:
        raise WebhookError("The address has an invalid port.")
    return url


def resolve(host: str, port: int) -> list[str]:
    """The addresses ``host`` points to, all of them public (unless private ones are allowed). WebhookError if not."""
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        raise WebhookError(f"Couldn't find the server {host}.")
    ips = list(dict.fromkeys(info[4][0].split("%", 1)[0] for info in infos))
    if not private_allowed():
        for ip in ips:
            if not _is_public(ipaddress.ip_address(ip)):
                raise WebhookError(f"{host} is a private or internal address. Webhooks only go to servers on the "
                                   "public internet.")
    if not ips:
        raise WebhookError(f"Couldn't find the server {host}.")
    return ips


def check_reachable(url: str) -> None:
    parts = urlsplit(url)
    resolve(parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80))


# --- secrets and signing ------------------------------------------------------------------------------------------

def new_secret() -> str:
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()


def encrypt(secret: str) -> str:
    from app.ai.keys import encrypt_secret
    return encrypt_secret(secret, PURPOSE)


def decrypt(token: str) -> str:
    from app.ai.keys import decrypt_secret
    return decrypt_secret(token, PURPOSE)


def sign(secret: str, msg_id: str, ts: int, body: bytes) -> str:
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


def verify(secret: str, headers: dict, body: bytes, tolerance: int = 300) -> bool:
    """What a receiver does (and what the docs show): the signature matches and the time is recent."""
    msg_id, ts = headers.get("webhook-id", ""), headers.get("webhook-timestamp", "")
    try:
        t = int(ts)
    except ValueError:
        return False
    if abs(time.time() - t) > tolerance:
        return False
    want = sign(secret, msg_id, t, body)
    return any(hmac.compare_digest(want, s) for s in headers.get("webhook-signature", "").split())


# --- managing addresses -------------------------------------------------------------------------------------------

def endpoints(db: Session, workspace_id: uuid.UUID) -> list[WebhookEndpoint]:
    return list(db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.workspace_id == workspace_id,
                                                         WebhookEndpoint.kind == "webhook")
                           .order_by(WebhookEndpoint.created_at)))


def clean_events(chosen, db: Session | None = None, ws: Workspace | None = None) -> list[str]:
    out = [e for e in EVENTS if e in set(chosen or [])]
    if not out:
        raise WebhookError("Pick at least one event to send.")
    if "audit.event" in out and db is not None:  # audit streaming is its own plan feature (app/audit_stream.py)
        from app import billing
        if problem := billing.feature_problem(db, ws, "audit_streaming"):
            raise WebhookError(problem)
    return out


def create(db: Session, ws: Workspace, user_id, url: str, events, description: str = "",
           include_quotes: bool = False, include_private: bool = False) -> tuple[WebhookEndpoint, str]:
    """A new address and its secret (shown once). Raises WebhookError. The caller audits and commits."""
    from app.ai.keys import available
    if not available():
        raise WebhookError("Webhooks need SECRET_KEY set on this server, so their secrets can be stored encrypted.")
    if len(endpoints(db, ws.id)) >= MAX_ENDPOINTS:
        raise WebhookError(f"A workspace can have up to {MAX_ENDPOINTS} webhook addresses.")
    url = check_url(url)
    check_reachable(url)
    secret = new_secret()
    ep = WebhookEndpoint(workspace_id=ws.id, url=url, description=" ".join((description or "").split())[:200] or None,
                         events=clean_events(events, db, ws), secret_enc=encrypt(secret), include_quotes=include_quotes,
                         include_private=include_private, created_by=user_id)
    db.add(ep)
    db.flush()
    return ep, secret


def rotate(ep: WebhookEndpoint) -> str:
    secret = new_secret()
    ep.secret_enc = encrypt(secret)
    ep.updated_at = now()
    return secret


def set_enabled(ep: WebhookEndpoint, on: bool) -> None:
    ep.enabled = on
    if on:
        ep.disabled_reason, ep.failed_in_a_row = None, 0
    ep.updated_at = now()


def deliveries(db: Session, endpoint_id: uuid.UUID, limit: int = 50) -> list[WebhookDelivery]:
    return list(db.scalars(select(WebhookDelivery).where(WebhookDelivery.endpoint_id == endpoint_id)
                           .order_by(WebhookDelivery.created_at.desc()).limit(limit)))


def resend(db: Session, d: WebhookDelivery) -> None:
    d.status, d.next_attempt_at, d.finished_at, d.attempts = "pending", now(), None, 0


# --- payloads -----------------------------------------------------------------------------------------------------

def _link(path: str) -> str | None:
    base = get_settings().base_url
    return base.rstrip("/") + path if base else None


def _iso(d) -> str | None:
    return d.isoformat() if d else None


def _envelope(event: str, ws: Workspace, data: dict) -> dict:
    return {"id": "evt_" + uuid.uuid4().hex, "type": event, "created_at": now().isoformat(),
            "workspace": {"id": str(ws.id), "slug": ws.slug, "name": ws.name}, "data": data}


def _project(p: Project) -> dict:
    return {"id": str(p.id), "name": p.name, "url": _link(f"/p/{p.id}")}


def interview_data(t: Transcript, p: Project) -> dict:
    return {"interview": {"id": str(t.id), "title": t.title, "participant": t.participant,
                          "interview_date": _iso(t.interview_date), "source": t.source,
                          "url": _link(f"/p/{p.id}/t/{t.id}"), "api": f"/api/v1/transcripts/{t.id}"},
            "project": _project(p)}


def tagged_data(h: Highlight, tag: Tag, p: Project, *, by_rule: bool, quotes: bool) -> dict:
    hl = {"id": str(h.id), "interview_id": str(h.transcript_id) if h.transcript_id else None,
          "start_ms": h.start_ms, "url": _link(f"/p/{p.id}/h/{h.id}")}
    if quotes:
        hl["text"] = h.text
    return {"highlight": hl, "tag": {"id": str(tag.id), "name": tag.name}, "by_rule": by_rule, "project": _project(p)}


def report_data(r: Report, p: Project) -> dict:
    return {"report": {"id": str(r.id), "title": r.title, "published_at": _iso(r.published_at),
                       "url": _link(f"/p/{p.id}/r/{r.id}")}, "project": _project(p)}


# --- queueing -----------------------------------------------------------------------------------------------------

def _live_endpoints(db: Session, ws: Workspace, event: str) -> list[WebhookEndpoint]:
    from app import billing
    eps = [e for e in db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.workspace_id == ws.id,
                                                               WebhookEndpoint.enabled.is_(True)))
           if event in e.events]
    # Slack connections (app/integrations/slack.py) are the "integrations" plan feature, webhooks their own;
    # the activity log stream (audit.event) is "audit_streaming".
    webhook_feature = "audit_streaming" if event == "audit.event" else FEATURE
    allowed = {k: billing.allows(db, ws, webhook_feature if k == "webhook" else "integrations")
               for k in {e.kind for e in eps}}
    return [e for e in eps if allowed[e.kind]]


def emit(db: Session, ws: Workspace, project: Project | None, event: str, make_data) -> int:
    """Queue ``event`` for every address in ``ws`` that wants it. ``make_data(include_quotes)`` builds the data.
    Returns how many deliveries were queued. The caller commits."""
    if get_settings().demo_mode:
        return 0
    n = 0
    for ep in _live_endpoints(db, ws, event):
        if project is not None and project.private and not ep.include_private:
            continue
        db.add(WebhookDelivery(endpoint_id=ep.id, event=event,
                               payload=_envelope(event, ws, make_data(ep.include_quotes))))
        n += 1
    return n


def test_payload(ws: Workspace) -> dict:
    return _envelope("ping", ws, {"message": "A test from Vaundro. Your webhook address works."})


# Events found in the session: collected before each flush (new transcripts, tags added to highlights) and queued
# just before commit, once everything has its id. Rules (app/tag_rules.py) run first, so their tags are included.
# The predefined automations (app/automations.py) are handed the same events just before webhooks queue theirs.

def _pending(session: Session) -> list:
    return session.info.setdefault("webhook_pending", [])


@sa_event.listens_for(Session, "before_flush")
def _before_flush(session: Session, _ctx, _instances) -> None:
    if session.info.get("no_automation"):
        return
    news = [o for o in session.new if isinstance(o, (Transcript, Highlight))]
    if news:
        from app import tag_rules
        tag_rules.on_flush(session, [o for o in news if isinstance(o, Transcript)],
                           [o for o in news if isinstance(o, Highlight)])
        from app.ai import tag_suggest
        tag_suggest.queue_new(session, [o for o in news if isinstance(o, Transcript)])
    pending = _pending(session)
    for o in itertools.chain(session.new, session.dirty):
        if isinstance(o, Transcript) and o in session.new:
            pending.append(("interview.added", o, None))
        elif isinstance(o, Highlight):
            added = inspect(o).attrs.tags.history.added
            rule_tags = session.info.get("rule_tags", {}).get(id(o), set())
            for tag in added or ():
                pending.append(("highlight.tagged", o, (tag, tag.id in rule_tags)))
    if not pending:
        session.info.pop("webhook_pending", None)


@sa_event.listens_for(Session, "before_commit")
def _before_commit(session: Session) -> None:
    if session.new or session.dirty or session.deleted:
        session.flush()  # so the events of this last change are collected too
    pending = session.info.pop("webhook_pending", None)
    session.info.pop("rule_tags", None)
    if not pending:
        return
    from app import automations
    automations.on_commit(session, pending)  # predefined automations hear the same events (app/automations.py)
    projects: dict = {}
    workspaces: dict = {}
    seen: set = set()
    count = 0
    with session.no_autoflush:
        for kind, obj, extra in pending:
            if count >= MAX_EVENTS_PER_COMMIT:
                log.warning("webhooks: more than %d events in one change; the rest were not sent",
                            MAX_EVENTS_PER_COMMIT)
                break
            st = inspect(obj)
            if st.deleted or st.was_deleted or obj.id is None:
                continue
            key = (kind, obj.id, extra[0].id if extra else None)
            if key in seen:
                continue
            seen.add(key)
            p = projects.get(obj.project_id) or session.get(Project, obj.project_id)
            if p is None:
                continue
            projects[p.id] = p
            ws = workspaces.get(p.workspace_id) or session.get(Workspace, p.workspace_id)
            workspaces[ws.id] = ws
            if kind == "interview.added":
                count += emit(session, ws, p, kind, lambda q, t=obj, p=p: interview_data(t, p))
            else:
                tag, by_rule = extra
                count += emit(session, ws, p, kind,
                              lambda q, h=obj, tag=tag, p=p, r=by_rule: tagged_data(h, tag, p, by_rule=r, quotes=q))


@sa_event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop("webhook_pending", None)
    session.info.pop("rule_tags", None)


# --- sending ------------------------------------------------------------------------------------------------------

class _PinnedHTTPS(http.client.HTTPSConnection):
    """Connects to an address that was checked, while still checking the certificate against the host name."""

    def __init__(self, host, port, ip, **kw):
        super().__init__(host, port, **kw)
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, port, ip, **kw):
        super().__init__(host, port, **kw)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


def post(url: str, secret: str, msg_id: str, payload: dict) -> tuple[int | None, str | None]:
    """Send one signed POST. (status, None) when it got an answer; (status or None, problem) otherwise."""
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    ts = int(time.time())
    return request(url, body, (("webhook-id", msg_id), ("webhook-timestamp", str(ts)),
                               ("webhook-signature", sign(secret, msg_id, ts, body)),
                               ("X-Vaundro-Event", payload.get("type", ""))))


def request(url: str, body: bytes, headers=()) -> tuple[int | None, str | None]:
    """POST ``body`` (JSON) to a checked, pinned address; no redirects. Same answer shape as ``post``."""
    parts = urlsplit(url)
    https = parts.scheme == "https"
    port = parts.port or (443 if https else 80)
    try:
        ip = resolve(parts.hostname or "", port)[0]
    except WebhookError as e:
        return None, str(e)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    host_header = parts.hostname if parts.port is None else f"{parts.hostname}:{parts.port}"
    conn = (_PinnedHTTPS(parts.hostname, port, ip, timeout=TIMEOUT, context=ssl.create_default_context())
            if https else _PinnedHTTP(parts.hostname, port, ip, timeout=TIMEOUT))
    expired = threading.Event()

    def stop():
        expired.set()
        if conn.sock is not None:
            try:
                conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
    deadline = threading.Timer(TOTAL_TIMEOUT, stop)
    deadline.daemon = True
    deadline.start()
    try:
        conn.putrequest("POST", path, skip_host=True, skip_accept_encoding=True)
        for k, v in (("Host", host_header), ("Content-Type", "application/json"), ("User-Agent", USER_AGENT),
                     ("Content-Length", str(len(body))), *headers):
            conn.putheader(k, v)
        conn.endheaders(body)
        resp = conn.getresponse()
        resp.read(10_000)
        status = resp.status
    except (OSError, http.client.HTTPException) as e:
        if expired.is_set():
            return None, f"No whole answer within {TOTAL_TIMEOUT} seconds."
        if isinstance(e, ssl.SSLError):
            return None, "The server's HTTPS certificate couldn't be checked."
        if isinstance(e, socket.timeout):
            return None, f"No answer within {TIMEOUT} seconds."
        return None, f"Couldn't connect ({type(e).__name__})."
    finally:
        deadline.cancel()
        conn.close()
    if 200 <= status < 300:
        return status, None
    if 300 <= status < 400:
        return status, f"Answered {status} (a redirect). Webhooks don't follow redirects: use the final address."
    return status, f"Answered {status}."


def _sender():
    """The function that sends; tests replace it."""
    return post


def send_one(db: Session, d: WebhookDelivery, ep: WebhookEndpoint) -> bool:
    """Try one delivery now and record the result. Returns True if it was accepted. The caller commits."""
    from app.ai.keys import KeyStoreError
    d.attempts += 1
    try:
        if ep.kind == "slack":
            from app.integrations import slack
            status, problem = slack.send(ep, d.payload)
        else:
            secret = decrypt(ep.secret_enc)
            status, problem = _sender()(ep.url, secret, d.payload.get("id") or str(d.id), d.payload)
    except KeyStoreError:
        status, problem = None, "The signing secret can't be read (SECRET_KEY changed?). Replace the secret."
    d.last_status, d.last_error, d.claimed_at = status, problem, None
    if problem is None:
        d.status, d.finished_at = "sent", now()
        if not d.is_test:
            ep.failed_in_a_row = 0
        return True
    if d.is_test or d.attempts > len(RETRY_AFTER):
        d.status, d.finished_at = "failed", now()
        if not d.is_test:
            ep.failed_in_a_row += 1
            if ep.enabled and ep.failed_in_a_row >= DISABLE_AFTER:
                ep.enabled = False
                ep.disabled_reason = (f"Turned off on {now():%-d %B %Y} after {DISABLE_AFTER} events in a row "
                                      "couldn't be delivered. Check the address, then turn it on again.")
                from app import audit
                audit.record(db, "webhook.auto_disabled", workspace_id=ep.workspace_id, target=ep.url,
                             failed=DISABLE_AFTER)
        return False
    d.status, d.next_attempt_at = "pending", now() + timedelta(seconds=RETRY_AFTER[d.attempts - 1])
    return False


def send_test(db: Session, ep: WebhookEndpoint, ws: Workspace) -> WebhookDelivery:
    d = WebhookDelivery(endpoint_id=ep.id, event="ping", payload=test_payload(ws), is_test=True, status="sending",
                        attempts=0)
    db.commit()  # no database connection held while the address takes its time to answer
    send_one(db, d, ep)
    db.add(d)
    return d


def run_due(db: Session, limit: int = 20) -> int:
    """Send deliveries that are due. Safe to run in more than one process at once. Returns how many it tried."""
    # A sender that stopped mid-send leaves "sending" rows: after 5 minutes they're due again.
    db.execute(update(WebhookDelivery).where(WebhookDelivery.status == "sending",
                                             WebhookDelivery.claimed_at < now() - timedelta(minutes=5))
               .values(status="pending", next_attempt_at=now()))
    rows = list(db.scalars(select(WebhookDelivery).where(WebhookDelivery.status == "pending",
                                                         WebhookDelivery.next_attempt_at <= now())
                           .order_by(WebhookDelivery.next_attempt_at).limit(limit).with_for_update(skip_locked=True)))
    for d in rows:
        d.status, d.claimed_at = "sending", now()
    db.commit()
    for d in rows:
        ep = db.get(WebhookEndpoint, d.endpoint_id)
        if ep is None:
            continue
        if not ep.enabled:
            d.status, d.finished_at, d.last_error = "failed", now(), "Not sent: the address was turned off."
            d.claimed_at = None
        else:
            db.commit()  # no transaction held open while the address answers
            send_one(db, d, ep)
        db.commit()
    return len(rows)


def prune(db: Session) -> int:
    n = db.execute(text("DELETE FROM webhook_deliveries WHERE created_at < now() - make_interval(days => :d) "
                        "AND status IN ('sent', 'failed')"), {"d": KEEP_DAYS}).rowcount
    db.commit()
    return n


_thread: threading.Thread | None = None
_stop = threading.Event()


def _loop(interval: float) -> None:
    from app.db import SessionLocal
    last_prune = 0.0
    while not _stop.wait(interval):
        try:
            with SessionLocal() as db:
                db.info["no_automation"] = True
                while run_due(db) and not _stop.is_set():
                    pass
                if time.time() - last_prune > 6 * 3600:
                    prune(db)
                    last_prune = time.time()
        except Exception:  # noqa: BLE001  (keep the thread alive; the next round tries again)
            log.exception("webhook sender failed")


def start_background(interval: float = 10) -> bool:
    global _thread
    s = get_settings()
    if s.demo_mode or not s.webhooks_background or (_thread and _thread.is_alive()):
        return False
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(interval,), name="webhooks", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()
