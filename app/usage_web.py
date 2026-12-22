"""POST /e (vaundro.com's counts) and GET /usage (the counts, behind a password). See app/usage.py."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app import auth, usage
from app.config import get_settings
from app.db import SessionLocal
from app.demo_mode import _limit_key

router = APIRouter()
BEACON_PATH = "/e"

# A visitor's page views in a day: anyone may post /e, so one address beyond this is a script, not a reader.
PER_VISITOR_DAILY = 100
visitors = auth.LoginThrottle(limit=PER_VISITOR_DAILY, window=24 * 3600)
# Wrong /usage passwords: the log-in page's limit, on its own counter.
usage_tries = auth.LoginThrottle()


@router.post(BEACON_PATH, include_in_schema=False)
async def beacon(request: Request):
    """navigator.sendBeacon from vaundro.com: the body is one event name, nothing else is read."""
    if not usage.site_enabled():
        raise HTTPException(404)
    try:
        raw = await request.body()
    except ClientDisconnect:  # the page closed mid-send: nothing to count, and not an error
        return Response(status_code=204)
    body = raw[:64].decode("ascii", "ignore").strip()
    key = _limit_key(auth.client_ip(request))  # one count per IPv4 address or IPv6 /64
    if body in usage.SITE_EVENTS and not visitors.blocked(key):
        visitors.fail(key)
        # in a worker thread: the database write would otherwise hold up every request on this event loop
        await run_in_threadpool(usage.record, body, cap=usage.SITE_DAILY_CAP)
    return Response(status_code=204)


@router.get("/usage", response_class=HTMLResponse, include_in_schema=False)
def usage_page(request: Request):
    if not get_settings().usage_view_password:
        raise HTTPException(404)
    ip = auth.client_ip(request)
    if usage_tries.blocked(ip):
        return Response("Too many wrong passwords. Wait 15 minutes and try again.", status_code=429)
    if not usage.password_ok(request.headers.get("authorization")):
        if request.headers.get("authorization"):  # a browser's first request carries none: not a guess
            usage_tries.fail(ip)
        return Response("Password needed.", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="Vaundro launch counts"'})
    with SessionLocal() as db:
        days, data = usage.table(db)
    from html import escape
    head = "".join(f"<th>{d.strftime('%d %b')}</th>" for d in days)

    def cell(event, d):
        t, f = data[event].get(d, (0, 0))
        return f"<td>{t}" + (f" <small>({f})</small>" if event in usage.DEMO_EVENTS and t else "") + "</td>"

    rows = "".join(
        f"<tr><th scope='row'>{escape(label)}</th><td><b>{sum(v[0] for v in data[e].values())}</b></td>"
        + "".join(cell(e, d) for d in days) + "</tr>"
        for e, label in usage.EVENTS.items())
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="robots" content="noindex">
<title>Launch counts</title><style>body{{font:14px system-ui;margin:1.5rem}}table{{border-collapse:collapse}}
th,td{{border:1px solid #ccc;padding:.25rem .5rem;text-align:right;white-space:nowrap}}th[scope=row]{{text-align:left}}
small{{color:#666}}</style></head><body><h1>Launch counts, last 30 days</h1>
<p>Daily totals only. For demo events, the number in brackets is how many demo copies did it for the first
time that day. Nothing else is stored.</p><div style="overflow-x:auto"><table><thead><tr><th>Event</th>
<th>30 days</th>{head}</tr></thead><tbody>{rows}</tbody></table></div></body></html>"""
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})
