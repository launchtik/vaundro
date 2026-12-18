"""What the Polar sandbox test (master plan step 16, 18 Dec 2026) showed that the fakes hadn't.

- A founding customer who changes plan or interval in Polar's portal keeps the first plan's launch discount (a
  fixed amount off): Starter founding ($10 off) moved to Team is charged $79, not Team's $59 launch price. The
  billing page showed $59. It now shows Polar's ``amount`` when it differs from the worked-out price.
- Moving from yearly back to monthly makes an order with a negative total (a credit). It showed as "$-261.00 Paid".
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.billing import web as billing_web
from app.db import SessionLocal
from app.models import BillingSubscription
from tests.test_account_center import order_event, polar_fake  # noqa: F401
from tests.test_billing import hosted, launch, main_user_id, new_ws, send_webhook, sub_event  # noqa: F401
from tests.test_billing import DISCOUNTS, yearly_launch  # noqa: F401


def _event(ws_id, sid, plan, amount, *, discount=None, later=0):
    ev = sub_event(ws_id, sid=sid, plan=plan, user_id=main_user_id(),
                   modified=datetime.now(timezone.utc) + timedelta(seconds=later))
    ev["data"]["amount"] = amount
    ev["data"]["currency"] = "usd"
    if discount:
        ev["data"]["discount_id"] = discount
    return ev


def test_founding_customer_who_changes_plan_sees_what_polar_charges(client, launch, polar_fake):
    answers, _ = polar_fake
    answers[("PATCH", "/v1/subscriptions/sub_sandbox_upgrade")] = {}
    ws = new_ws(client)
    sid = "sub_sandbox_upgrade"
    assert send_webhook(client, _event(ws["id"], sid, "starter", 1900, discount=DISCOUNTS["starter"])).status_code == 202
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "$19 a month for the first 12 months, then $29" in page and "as Polar charges it now" not in page

    # Polar's portal: Starter -> Team. The Starter discount ($10 off) stays on the subscription.
    send_webhook(client, _event(ws["id"], sid, "team", 7900, discount=DISCOUNTS["starter"], later=5))
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "$79.00 a month, as Polar charges it now" in page
    assert "$59 a month for the first 12 months" not in page
    assert "Founding customer" in page
    with SessionLocal() as db:
        sub = db.scalar(select(BillingSubscription).where(BillingSubscription.polar_subscription_id == sid))
        assert (sub.plan, sub.amount, sub.currency, sub.founding) == ("team", 7900, "usd", True)


def test_list_price_matches_without_a_note(client, hosted):
    ws = new_ws(client)
    send_webhook(client, _event(ws["id"], "sub_sandbox_list", "team", 8900))
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "$89 a month" in page and "as Polar charges it now" not in page


def test_a_webhook_without_amount_keeps_the_old_one(client, hosted):
    ws = new_ws(client)
    send_webhook(client, _event(ws["id"], "sub_sandbox_keep", "team", 8900))
    ev = sub_event(ws["id"], sid="sub_sandbox_keep", plan="team", user_id=main_user_id(),
                   modified=datetime.now(timezone.utc) + timedelta(seconds=5))
    send_webhook(client, ev)
    with SessionLocal() as db:
        assert db.scalar(select(BillingSubscription.amount).where(
            BillingSubscription.polar_subscription_id == "sub_sandbox_keep")) == 8900


def _patches(calls):
    return [(path, payload) for method, path, payload in calls if method == "PATCH"]


def test_founding_plan_change_gets_the_new_plans_launch_discount(client, launch, polar_fake):
    """Decided 18 Dec 2026: a founding customer who changes plan pays the new plan's launch price."""
    answers, calls = polar_fake
    sid = "sub_swap_team"
    answers[("PATCH", f"/v1/subscriptions/{sid}")] = {}
    ws = new_ws(client)
    send_webhook(client, _event(ws["id"], sid, "starter", 1900, discount=DISCOUNTS["starter"]))
    assert _patches(calls) == []  # right discount already: nothing to do

    r = send_webhook(client, _event(ws["id"], sid, "team", 7900, discount=DISCOUNTS["starter"], later=5))
    assert r.status_code == 202
    assert _patches(calls) == [(f"/v1/subscriptions/{sid}", {"discount_id": DISCOUNTS["team"]})]

    # Polar's webhook for the swap carries Team's discount: no second call.
    send_webhook(client, _event(ws["id"], sid, "team", 5900, discount=DISCOUNTS["team"], later=10))
    assert len(_patches(calls)) == 1
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "$59 a month for the first 12 months" in page and "as Polar charges it now" not in page


def test_monthly_to_yearly_gets_the_yearly_launch_discount(client, yearly_launch, polar_fake):
    answers, calls = polar_fake
    sid = "sub_swap_yearly"
    answers[("PATCH", f"/v1/subscriptions/{sid}")] = {}
    ws = new_ws(client)
    send_webhook(client, _event(ws["id"], sid, "starter", 1900, discount=DISCOUNTS["starter"]))
    send_webhook(client, _event(ws["id"], sid, "starter_yearly", 28000, discount=DISCOUNTS["starter"], later=5))
    assert _patches(calls) == [(f"/v1/subscriptions/{sid}", {"discount_id": DISCOUNTS["starter_yearly"]})]


def test_no_swap_for_non_founding_ended_or_after_the_launch_months(client, launch, polar_fake):
    answers, calls = polar_fake
    ws = new_ws(client)
    # Not a founding customer: no launch discount to follow.
    send_webhook(client, _event(ws["id"], "sub_plain", "team", 8900))
    # Ended plan: nothing to swap.
    send_webhook(client, _event(ws["id"], "sub_gone", "starter", 1900, discount=DISCOUNTS["starter"]))
    ev = _event(ws["id"], "sub_gone", "team", 7900, discount=DISCOUNTS["starter"], later=5)
    ev["data"]["status"] = "canceled"
    ev["data"]["ended_at"] = datetime.now(timezone.utc).isoformat()
    send_webhook(client, ev)
    # Past the 12 launch months.
    ws2 = new_ws(client)
    send_webhook(client, _event(ws2["id"], "sub_old", "starter", 1900, discount=DISCOUNTS["starter"]))
    with SessionLocal() as db:
        sub = db.scalar(select(BillingSubscription).where(BillingSubscription.polar_subscription_id == "sub_old"))
        sub.created_at = datetime.now(timezone.utc) - timedelta(days=400)
        db.commit()
    send_webhook(client, _event(ws2["id"], "sub_old", "team", 7900, discount=DISCOUNTS["starter"], later=5))
    assert _patches(calls) == []


def test_a_polar_error_doesnt_fail_the_webhook(client, launch, polar_fake):
    from app.billing.polar import PolarError
    answers, calls = polar_fake
    sid = "sub_swap_fails"
    answers[("PATCH", f"/v1/subscriptions/{sid}")] = PolarError("Polar answered 422", 422)
    ws = new_ws(client)
    send_webhook(client, _event(ws["id"], sid, "starter", 1900, discount=DISCOUNTS["starter"]))
    r = send_webhook(client, _event(ws["id"], sid, "team", 7900, discount=DISCOUNTS["starter"], later=5))
    assert r.status_code == 202
    with SessionLocal() as db:
        assert db.scalar(select(BillingSubscription.plan).where(BillingSubscription.polar_subscription_id == sid)) == "team"


def test_a_credit_shows_as_a_credit(client, polar_fake):
    ws = new_ws(client)
    sid = "sub_sandbox_credit"
    send_webhook(client, _event(ws["id"], sid, "starter", 2900))
    send_webhook(client, order_event(sid, amount=-26100, reason="subscription_update"))
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "-$261.00" in page and "$-261.00" not in page
    row = page[page.index("-$261.00"):][:400]
    assert "Credit" in row


def test_money():
    assert billing_web.money(-26100, "usd") == "-$261.00"
    assert billing_web.money(5997, "usd") == "$59.97"
    assert billing_web.money(-500, "eur") == "-5.00 EUR"
