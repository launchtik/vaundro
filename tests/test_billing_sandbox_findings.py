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
from tests.test_billing import DISCOUNTS


def _event(ws_id, sid, plan, amount, *, discount=None, later=0):
    ev = sub_event(ws_id, sid=sid, plan=plan, user_id=main_user_id(),
                   modified=datetime.now(timezone.utc) + timedelta(seconds=later))
    ev["data"]["amount"] = amount
    ev["data"]["currency"] = "usd"
    if discount:
        ev["data"]["discount_id"] = discount
    return ev


def test_founding_customer_who_changes_plan_sees_what_polar_charges(client, launch):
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
