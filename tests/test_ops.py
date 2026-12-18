"""The operator's admin dashboard (/ops): who can open it, what it shows, and what it never shows."""
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app import billing, cli, ops
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, BillingSubscription, RestoreDrill, TranscriptionUsage, User, Workspace
from tests.conftest import MAIN_EMAIL
from tests.test_billing import hosted, main_user_id  # noqa: F401

UTC = timezone.utc


def two_factor_on(email):
    with SessionLocal() as db:
        db.execute(update(User).where(User.email == email).values(totp_enabled_at=datetime.now(UTC)))
        db.commit()


@pytest.fixture
def operator(new_client, monkeypatch):
    """A signed-in account named in OPERATOR_EMAILS, with two-factor sign-in on."""
    c = new_client()
    monkeypatch.setattr(get_settings(), "operator_emails", f" Someone@else.example , {c.email.upper()} ")
    two_factor_on(c.email)
    return c


def test_off_by_default(client):
    assert get_settings().operator_emails == ""
    assert client.get("/ops").status_code == 404
    assert client.post("/ops/restore-drill", data={"copy_key": "x"}).status_code == 404
    assert "Operator dashboard" not in client.get("/account").text
    with SessionLocal() as db:
        assert db.scalar(select(RestoreDrill).where(RestoreDrill.copy_key == "x")) is None


def test_anonymous_is_sent_to_sign_in(app):
    from fastapi.testclient import TestClient
    with TestClient(app) as anon:
        r = anon.get("/ops", follow_redirects=False)
    assert r.status_code in (303, 307) and "/login" in r.headers["location"]


def test_only_the_named_account_and_only_with_two_factor(client, new_client, monkeypatch):
    c = new_client()
    monkeypatch.setattr(get_settings(), "operator_emails", c.email)
    # a workspace owner who isn't the operator sees nothing
    assert client.get("/ops").status_code == 404
    # the operator without two-factor sign-in is asked to turn it on
    r = c.get("/ops")
    assert r.status_code == 403 and "two-factor" in r.text and "/account/2fa" in r.text
    assert c.post("/ops/restore-drill", data={"copy_key": "early"}).status_code == 404
    two_factor_on(c.email)
    r = c.get("/ops")
    assert r.status_code == 200 and "Operator dashboard" in r.text
    assert 'href="/ops"' in c.get("/account").text          # the sidebar link, for the operator only
    assert 'href="/ops"' not in client.get("/account").text
    with SessionLocal() as db:
        ev = db.scalars(select(AuditEvent).where(AuditEvent.action == "operator.dashboard_opened")
                        .order_by(AuditEvent.id.desc())).first()
        assert ev is not None and ev.actor_email == c.email and ev.workspace_id is None


def test_never_in_the_demo(operator, monkeypatch):
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    assert not ops.is_operator(type("U", (), {"email": operator.email})())


def test_shows_no_interview_content(operator):
    c = operator
    ws_url = c.post("/workspaces", data={"name": "Opsco research"}, follow_redirects=False).headers["location"]
    p_url = c.post(f"{ws_url}/projects", data={"name": "Projectname-zq81", "description": "Projdesc-zq81"},
                   follow_redirects=False).headers["location"]
    body = "Ana: Bodytext-zq81 the export is too slow.\nMe: thanks."
    t_url = c.post(f"{p_url}/transcripts/paste", data={"title": "Calltitle-zq81", "body": body},
                   follow_redirects=False).headers["location"].split("?")[0]
    s = body.index("Bodytext")
    assert c.post(f"{t_url}/highlights", json={"start": s, "end": s + 20, "new_tags": ["Tagname-zq81"],
                                               "note": "Notetext-zq81"}).status_code == 201

    page = c.get("/ops").text
    assert "Opsco research" in page                      # the workspace, by name
    assert "zq81" not in page                            # nothing from inside it
    assert 'name="robots" content="noindex' in page


def test_customer_row_counts_and_sizes(operator):
    c = operator
    ws_url = c.post("/workspaces", data={"name": "Sizeco"}, follow_redirects=False).headers["location"]
    p_url = c.post(f"{ws_url}/projects", data={"name": "P"}, follow_redirects=False).headers["location"]
    c.post(f"{p_url}/transcripts/paste", data={"title": "T", "body": secrets.token_hex(3000)})
    with SessionLocal() as db:
        rows, total = ops.customers(db)
    row = next(r for r in rows if r.name == "Sizeco")
    assert total >= len(rows) and row.contact == c.email
    assert row.editors == 1 and row.viewers == 0 and row.stored_bytes > 1000
    assert row.status == "unlimited" and not row.attention


def _sub(user_id, plan, interval="month", status="active", *, founding=False, cancel=False,
         created=None, period_end=None, ended=None):
    now = datetime.now(UTC)
    return BillingSubscription(
        polar_subscription_id=f"sub_ops_{plan}_{interval}_{status}_{founding}_{cancel}_{now.timestamp()}",
        polar_customer_id="cus_ops", user_id=user_id, plan=plan, billing_interval=interval, founding=founding,
        status=status, current_period_start=now - timedelta(days=5),
        current_period_end=period_end or now + timedelta(days=25), cancel_at_period_end=cancel,
        ended_at=ended, created_at=created or now - timedelta(days=5))


def test_prices_per_month():
    now = datetime(2027, 3, 1, tzinfo=UTC)
    new = now - timedelta(days=10)
    old = now - timedelta(days=400)
    assert ops.monthly_value(_sub(None, "starter", founding=True, created=new), now) == 19
    assert ops.monthly_value(_sub(None, "starter", founding=True, created=old), now) == 29
    assert ops.monthly_value(_sub(None, "starter", created=new), now) == 29
    assert ops.monthly_value(_sub(None, "team", "year", created=new), now) == pytest.approx(890 / 12)
    assert ops.monthly_value(_sub(None, "business", "year", founding=True, created=new), now) == pytest.approx(1490 / 12)
    assert ops.monthly_value(_sub(None, "nonsense", created=new), now) == 0
    # a founding monthly plan that renews after its 12 launch months is charged the list price
    late = _sub(None, "team", founding=True, created=now - timedelta(days=360), period_end=now + timedelta(days=10))
    assert ops.monthly_value(late, now) == 59 and ops.charge_amount(late, now) == 89
    assert ops.charge_amount(_sub(None, "team", "year", founding=True, created=new), now) == 590


def test_revenue_from_billing_rows(client, hosted):  # noqa: F811
    uid = uuid.UUID(main_user_id())
    with SessionLocal() as db:
        before = ops.revenue(db)
        rows = [
            _sub(uid, "starter", founding=True),                     # $19
            _sub(uid, "team", "year"),                               # $890 / 12
            _sub(uid, "business", cancel=True),                      # $199, ending
            _sub(uid, "team", status="past_due"),                    # not in MRR
            _sub(uid, "business", status="incomplete"),              # never started: ignored
            _sub(uid, "team", status="canceled", ended=datetime.now(UTC) - timedelta(days=2)),
        ]
        db.add_all(rows)
        db.flush()
        after = ops.revenue(db)
        db.rollback()
    assert before.on and after.on
    assert after.paying - before.paying == 3
    assert after.mrr - before.mrr == pytest.approx(19 + 890 / 12 + 199)
    assert after.arr == pytest.approx(after.mrr * 12)
    assert after.ending - before.ending == 1 and after.ending_mrr - before.ending_mrr == pytest.approx(199)
    assert after.past_due - before.past_due == 1 and after.past_due_mrr - before.past_due_mrr == pytest.approx(89)
    assert after.ended_30 - before.ended_30 == 1
    assert after.new_30 - before.new_30 == 5
    assert len(after.renewals) - len(before.renewals) == 2   # the cancelled one doesn't renew
    assert any(r.amount == 890 and r.payer == MAIN_EMAIL for r in after.renewals)


def test_revenue_is_off_on_self_host(client):
    assert not billing.enabled()
    with SessionLocal() as db:
        assert ops.revenue(db).on is False


def test_page_with_billing_on(operator, hosted):  # noqa: F811
    r = operator.get("/ops")
    assert r.status_code == 200
    assert "Monthly recurring" in r.text and "Customers and usage" in r.text
    assert "Margin by plan" in r.text and "<td>Business</td>" in r.text


FAKE_COSTS = {"cost_railway_usd": 50, "cost_r2_usd": 5.5, "cost_resend_usd": 20, "cost_sentry_usd": 0,
              "cost_other_usd": 4.5, "cost_transcription_per_hour_usd": 0.04}


def test_costs_and_margin_per_plan(client, hosted, monkeypatch):  # noqa: F811
    for k, v in FAKE_COSTS.items():
        monkeypatch.setattr(get_settings(), k, v)
    uid = uuid.UUID(main_user_id())
    with SessionLocal() as db:
        before = ops.costs(db, ops.revenue(db))
        team = _sub(uid, "team")                                          # $89 a month
        db.add(team)
        db.flush()
        tag = secrets.token_hex(4)
        db.add_all([Workspace(name="Costco", slug=f"costco-{tag}-{i}", billing_subscription_id=team.id)
                    for i in range(2)])
        db.add_all([TranscriptionUsage(seconds=3 * 3600, billing_subscription_id=team.id),
                    TranscriptionUsage(seconds=3600),                       # a trial's hour
                    TranscriptionUsage(seconds=7200, billing_subscription_id=team.id,   # last month: not counted
                                       recorded_at=datetime.now(UTC).replace(day=1) - timedelta(days=1))])
        db.flush()
        rev = ops.revenue(db)
        after = ops.costs(db, rev)
        db.rollback()
    b, a = ({ln.plan: ln for ln in c.lines} for c in (before, after))
    t, n = a["Team"], a[ops.NO_PLAN]
    assert [ln.plan for ln in after.lines] == ["Starter", "Team", "Business", ops.NO_PLAN]
    assert t.customers - b["Team"].customers == 1 and t.revenue - b["Team"].revenue == pytest.approx(89)
    assert t.workspaces - b["Team"].workspaces == 2
    assert t.hours - b["Team"].hours == pytest.approx(3) and n.hours - b[ops.NO_PLAN].hours == pytest.approx(1)
    assert t.transcription == pytest.approx(t.hours * 0.04)
    assert after.fixed_total == 80 and after.fixed == [("Railway", 50), ("R2 storage", 5.5), ("Resend", 20),
                                                       ("Sentry", 0), ("Other", 4.5)]
    total_ws = sum(ln.workspaces for ln in after.lines)
    assert t.fixed == pytest.approx(80 * t.workspaces / total_ws)
    assert sum(ln.fixed for ln in after.lines) == pytest.approx(80)
    assert t.margin == pytest.approx(t.revenue - t.transcription - t.fixed)
    assert after.revenue == pytest.approx(rev.mrr)
    assert after.total == pytest.approx(80 + sum(ln.hours for ln in after.lines) * 0.04)
    assert after.margin == pytest.approx(after.revenue - after.total)


def test_costs_show_zeros_when_nothing_is_set(operator, monkeypatch):
    monkeypatch.setattr(get_settings(), "cost_transcription_per_hour_usd", 0)
    with SessionLocal() as db:
        c = ops.costs(db, ops.revenue(db))
    assert [ln.plan for ln in c.lines] == [ops.NO_PLAN]           # billing off: no plans to split by
    assert c.total == 0 and c.revenue == 0 and c.margin == 0 and c.lines[0].fixed == 0
    r = operator.get("/ops")
    assert r.status_code == 200 and "Costs and margin (estimate)" in r.text
    assert "<dt>Monthly cost</dt><dd>$0</dd>" in r.text and "<dt>Margin</dt><dd>$0</dd>" in r.text
    assert "Railway $0, R2 storage $0" in r.text


def test_record_a_restore_drill(operator):
    r = operator.post("/ops/restore-drill", data={"copy_key": "  backups/2026-12-17.age  "}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/ops")
    with SessionLocal() as db:
        d = ops.last_drill(db)
        assert d.copy_key == "backups/2026-12-17.age" and d.recorded_by == operator.email
        ev = db.scalars(select(AuditEvent).where(AuditEvent.action == "operator.restore_drill_recorded")
                        .order_by(AuditEvent.id.desc())).first()
        assert ev.target == "backups/2026-12-17.age"


def test_restore_drill_from_the_command_line(client, capsys):
    assert cli.main(["backup", "drill-done", "copy-from-cli"]) in (None, 0)
    assert "Restore drill recorded" in capsys.readouterr().out
    with SessionLocal() as db:
        d = ops.last_drill(db)
        assert d.copy_key == "copy-from-cli" and d.recorded_by == "vaundro CLI"


def test_restore_drill_due_only_with_backups(client):
    with SessionLocal() as db:
        infra = ops.infrastructure(db)
        assert infra.backups["enabled"] or infra.drill_due is False


def test_formatters():
    assert ops.size(None) == "0 B" and ops.size(2048) == "2.0 kB" and ops.size(3_400_000_000) == "3.4 GB"
    assert ops.money(1234.0) == "$1,234" and ops.money(74.1666) == "$74.17"
    assert ops.money(-40.5) == "-$40.50" and ops.money(-0.001) == "$0" and ops.money(0.04) == "$0.04"
    now = datetime(2027, 1, 1, tzinfo=UTC)
    assert ops.ago(None) == "never" and ops.ago(now - timedelta(days=3), now) == "3 days ago"
