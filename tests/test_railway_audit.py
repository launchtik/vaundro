"""Copying Railway's audit log (app/railway_audit.py). Never calls the real Railway API."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app import railway_audit
from app.config import Settings
from app.db import SessionLocal
from app.models import RailwayAuditEvent, RailwayAuditRun

TOKEN = "rw-test-token-123456"
WS = "ws-1"
PROJECT = "proj-1"


def _settings(**kw):
    base = dict(railway_audit_token=TOKEN, railway_project_id=PROJECT, railway_api_url="https://railway.test/graphql")
    base.update(kw)
    return Settings(**base)


def _node(i, project=PROJECT, event="ContainerAccess.tunnel", when=None):
    when = when or datetime.now(timezone.utc) - timedelta(minutes=i)
    return {"node": {"id": f"evt-{i}", "eventType": event, "createdAt": when.isoformat().replace("+00:00", "Z"),
                     "workspaceId": WS, "projectId": project, "environmentId": "env-1",
                     "payload": {"targetKind": "database", "sourceIp": "203.0.113.7"},
                     "context": {"user": {"id": "u1", "email": "owner@example.com"}}}}


class FakeRailway:
    """Serves auditLogs in pages of the given size, newest first, like Railway does with sort: desc."""

    def __init__(self, nodes, page_size=2, errors=None):
        self.nodes, self.page_size, self.errors = nodes, page_size, errors
        self.calls = []

    def __call__(self, url, body, headers):
        self.calls.append((url, body, headers))
        assert headers["Authorization"] == f"Bearer {TOKEN}"
        if self.errors:
            return {"errors": [{"message": self.errors}]}
        if "project(" in body["query"]:
            return {"data": {"project": {"workspaceId": WS}}}
        assert body["variables"]["workspaceId"] == WS
        start = int(body["variables"]["after"] or 0)
        page = self.nodes[start:start + self.page_size]
        end = start + len(page)
        return {"data": {"auditLogs": {"edges": page,
                                       "pageInfo": {"endCursor": str(end), "hasNextPage": end < len(self.nodes)}}}}


@pytest.fixture
def clean(client):
    # the table refuses DELETE of rows under a year old, so tests use their own ids and count from a baseline
    with SessionLocal() as db:
        db.execute(text("DELETE FROM railway_audit_runs"))
        db.commit()
    yield


def _ids(db, prefix="evt-"):
    return set(db.scalars(select(RailwayAuditEvent.id).where(RailwayAuditEvent.id.like(prefix + "%"))))


def test_off_without_token(client):
    assert not railway_audit.enabled(Settings(railway_audit_token=None))
    with SessionLocal() as db, pytest.raises(railway_audit.RailwayAuditError, match="not set"):
        railway_audit.copy_once(db, Settings(railway_audit_token=None))
    assert client.get("/healthz/railway-audit").json()["enabled"] is False


def test_copies_all_pages_and_skips_duplicates(clean):
    nodes = [_node(i) for i in range(5)] + [_node(5, project=None, event="Member.added"),
                                            _node(6, project="other-project")]
    fake = FakeRailway(nodes, page_size=2)
    with SessionLocal() as db:
        run = railway_audit.copy_once(db, _settings(), post=fake)
        assert run.ok and run.fetched == 6 and run.added == 6
        stored = _ids(db)
        # this project's entries and the workspace-level one, not the other project's
        assert {f"evt-{i}" for i in range(6)} <= stored and "evt-6" not in stored
        e = db.get(RailwayAuditEvent, "evt-0")
        assert e.event_type == "ContainerAccess.tunnel" and e.payload["sourceIp"] == "203.0.113.7"
        assert e.context["user"]["email"] == "owner@example.com" and e.workspace_id == WS
        # workspace looked up from the project, then 4 pages
        assert "project(" in fake.calls[0][1]["query"] and len(fake.calls) == 5
        # a second run adds nothing
        again = railway_audit.copy_once(db, _settings(), post=FakeRailway(nodes))
        assert again.ok and again.added == 0 and again.fetched == 6


def test_all_projects_and_explicit_workspace(clean):
    fake = FakeRailway([_node(10, project="other-project"), _node(11)], page_size=10)
    with SessionLocal() as db:
        railway_audit.copy_once(db, _settings(railway_audit_project_id="all", railway_audit_workspace_id=WS), post=fake)
        assert {"evt-10", "evt-11"} <= _ids(db)
    assert len(fake.calls) == 1  # no project lookup when the workspace is given


def test_copies_are_append_only(clean):
    with SessionLocal() as db:
        railway_audit.copy_once(db, _settings(), post=FakeRailway([_node(20)]))
    for sql in ("UPDATE railway_audit_events SET event_type = 'x' WHERE id = 'evt-20'",
                "DELETE FROM railway_audit_events WHERE id = 'evt-20'",
                "TRUNCATE railway_audit_events"):
        with SessionLocal() as db, pytest.raises(DBAPIError):
            db.execute(text(sql))
            db.commit()


def test_failure_is_recorded_without_the_token(clean):
    fake = FakeRailway([], errors=f"Not Authorized for {TOKEN}")
    with SessionLocal() as db:
        with pytest.raises(railway_audit.RailwayAuditError) as exc:
            railway_audit.copy_once(db, _settings(), post=fake)
        assert TOKEN not in str(exc.value) and "Not Authorized" in str(exc.value)
        run = db.scalars(select(RailwayAuditRun).order_by(RailwayAuditRun.id.desc())).first()
        assert not run.ok and TOKEN not in run.error and run.finished_at is not None
        st = railway_audit.status(db, _settings())
        assert st["enabled"] and st["stale"] and st["last_run_ok"] is False


def test_failed_page_saves_nothing_from_that_run(clean):
    class Flaky(FakeRailway):
        def __call__(self, url, body, headers):
            if body["variables"].get("after") == "1":
                raise railway_audit.RailwayAuditError("could not reach the Railway API: timeout")
            return super().__call__(url, body, headers)

    with SessionLocal() as db:
        with pytest.raises(railway_audit.RailwayAuditError):
            railway_audit.copy_once(db, _settings(railway_audit_workspace_id=WS),
                                    post=Flaky([_node(30), _node(31)], page_size=1))
        assert "evt-30" not in _ids(db)
        # the next run picks it up
        railway_audit.copy_once(db, _settings(railway_audit_workspace_id=WS),
                                post=FakeRailway([_node(30), _node(31)], page_size=1))
        assert {"evt-30", "evt-31"} <= _ids(db)


def test_status_and_health_endpoint(clean, client):
    with SessionLocal() as db:
        railway_audit.copy_once(db, _settings(), post=FakeRailway([_node(40)]))
        st = railway_audit.status(db, _settings())
        assert st["enabled"] and not st["stale"] and st["last_run_ok"] is True and st["entries_kept"] >= 1
    body = client.get("/healthz/railway-audit").json()
    assert set(body) == {"enabled", "interval_minutes", "last_success", "last_run_ok", "stale", "entries_kept"}


def test_cli_list_and_prune(clean, capsys, monkeypatch):
    from app import cli
    with SessionLocal() as db:
        railway_audit.copy_once(db, _settings(), post=FakeRailway([_node(50)]))
        db.execute(text("INSERT INTO railway_audit_events (id, created_at, event_type) VALUES "
                        "('old-1', now() - interval '400 days', 'ContainerAccess.tunnel')"))
        db.commit()
    cli.main(["railway-audit", "list", "--limit", "500"])
    out = capsys.readouterr().out
    assert "ContainerAccess.tunnel\towner@example.com\tdatabase\t203.0.113.7" in out
    cli.main(["prune-logs"])
    assert "Deleted 1 copied Railway audit log entries" in capsys.readouterr().out
    with SessionLocal() as db:
        assert db.get(RailwayAuditEvent, "old-1") is None and db.get(RailwayAuditEvent, "evt-50") is not None
        assert db.scalar(select(func.count()).select_from(RailwayAuditEvent)) >= 1
