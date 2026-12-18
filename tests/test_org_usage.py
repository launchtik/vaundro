"""Organization usage for Business plans (master plan step 73): /org/usage."""
import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.billing import usage as plan_usage
from app.db import SessionLocal
from app.models import ApiToken, BillingSubscription, TranscriptionUsage, Workspace
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401  (fixture)
from tests.test_billing_matrix import add_usage
from tests.test_org import _business, _email, _user

HOUR = 3600.0


def _section(client, sub_id):
    """The part of /org/usage for one plan (the main account may pay for several in the test database)."""
    page = client.get("/org/usage")
    assert page.status_code == 200
    return page.text.split(f'id="usage-{sub_id}"', 1)[1].split("</section>", 1)[0]


def _cells(page, name):
    """The cells of the 'This month by workspace' row for a workspace."""
    row = re.search(rf'<tr><td><a href="/w/[^"]+/usage">{re.escape(name)}</a></td>(.*?)</tr>', page, re.S).group(1)
    return re.findall(r"<td[^>]*>([^<]*)</td>", row)


def test_hours_are_one_pool_and_match_transcription_usage(client, hosted):
    sub_id, wss = _business(client, 2)
    now = datetime.now(timezone.utc)
    add_usage(wss[0]["id"], 3 * HOUR, sub_id, now)
    add_usage(wss[1]["id"], 1.5 * HOUR, sub_id, now)
    add_usage(wss[1]["id"], 7 * HOUR, sub_id, now - timedelta(days=62))  # an earlier month: history only
    # a workspace outside the subscription, on its own plan, is never counted
    outside = new_ws(client)
    other_sub = put_on_plan(client, outside["id"], plan="team")
    with SessionLocal() as db:
        other_id = db.get(Workspace, outside["id"]).billing_subscription_id
    assert other_sub and other_id != sub_id
    add_usage(outside["id"], 9 * HOUR, other_id, now)

    with SessionLocal() as db:
        sub = db.get(BillingSubscription, sub_id)
        start, _ = plan_usage.month_of(sub)
        in_table = db.scalar(select(func.sum(TranscriptionUsage.seconds)).where(
            TranscriptionUsage.billing_subscription_id == sub_id, TranscriptionUsage.recorded_at >= start))
        for w in wss:  # the pool really is shared: every covered workspace sees the same use
            a = plan_usage.allowance(db, db.get(Workspace, w["id"]))
            assert (a.limit_s, a.used_s) == (150 * HOUR, 4.5 * HOUR)
    assert in_table == 4.5 * HOUR

    text = _section(client, sub_id)
    assert "4.5 of 150 hours used this month, 145.5 left" in text
    assert _cells(text, wss[0]["name"])[0] == "3"
    assert _cells(text, wss[1]["name"])[0] == "1.5"
    assert outside["name"] not in text
    # 6-month history: this month and the earlier one, never the outside workspace's 9 hours
    assert text.count("<tr><td class=\"nowrap\">") == 6
    assert ">7<" in text and ">9<" not in text


def test_owner_and_viewer_counts_and_api_use(client, hosted, new_client):
    sub_id, wss = _business(client, 2)
    viewer = new_client()
    client.post(f"/org/{sub_id}/add", data={"email": _email(viewer), "role": "viewer", "ws": [wss[0]["id"]]})
    with SessionLocal() as db:
        for uid, used in ((_user(_email(client)).id, datetime.now(timezone.utc)), (_user(_email(viewer)).id, None)):
            db.add(ApiToken(user_id=uid, name="t", token_hash=uuid.uuid4().hex, prefix="vd_x", last_used_at=used))
        db.commit()
    with SessionLocal() as db:
        n_tokens = db.scalar(select(func.count()).select_from(ApiToken).where(
            ApiToken.user_id.in_([_user(_email(client)).id, _user(_email(viewer)).id])))
    text = _section(client, sub_id)
    assert _cells(text, wss[0]["name"])[1:] == ["1", "1"]
    assert _cells(text, wss[1]["name"])[1:] == ["1", "0"]
    assert f"{n_tokens} API tokens held by people in these workspaces" in text
    assert "300 requests a minute" in text


def test_access_as_on_org(client, hosted, new_client):
    sub_id, wss = _business(client)
    other = new_client()
    assert other.get("/org/usage").status_code == 404
    # an owner of a covered workspace who isn't an organization admin
    client.post(f"/w/{wss[0]['slug']}/members/invite", data={"email": _email(other), "role": "owner"})
    assert other.get("/org/usage").status_code == 404
    client.post(f"/org/{sub_id}/admins", data={"email": _email(other)})
    assert other.get("/org/usage").status_code == 200
    # the workspace usage page links here only for people who manage the plan
    assert "/org/usage" in client.get(f"/w/{wss[0]['slug']}/usage").text
    member = new_client()
    client.post(f"/w/{wss[0]['slug']}/members/invite", data={"email": _email(member), "role": "editor"})
    page = member.get(f"/w/{wss[0]['slug']}/usage")
    assert page.status_code == 200 and "/org/usage" not in page.text


def test_off_when_not_hosted_or_not_business(client, hosted, new_client):
    from tests.test_billing import send_webhook, sub_event
    c = new_client()
    ws = new_ws(c)
    assert send_webhook(c, sub_event(ws["id"], plan="team", user_id=str(_user(_email(c)).id))).status_code == 202
    assert c.get("/org/usage").status_code == 404


def test_not_hosted(client):
    assert client.get("/org/usage").status_code == 404


def test_no_research_on_the_page(client, hosted):
    sub_id, wss = _business(client)
    client.post(f"/api/v1/workspaces/{wss[0]['id']}/projects", json={"name": "Secret plans"})
    assert "Secret plans" not in client.get("/org/usage").text
