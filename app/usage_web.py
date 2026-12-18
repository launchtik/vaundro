"""POST /e (vaundro.com's counts) and GET /usage (the counts, behind a password). See app/usage.py."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from app import usage
from app.config import get_settings
from app.db import SessionLocal

router = APIRouter()
BEACON_PATH = "/e"


@router.post(BEACON_PATH, include_in_schema=False)
async def beacon(request: Request):
    """navigator.sendBeacon from vaundro.com: the body is one event name, nothing else is read."""
    if not usage.site_enabled():
        raise HTTPException(404)
    body = (await request.body())[:64].decode("ascii", "ignore").strip()
    if body in usage.SITE_EVENTS:
        usage.record(body, cap=usage.SITE_DAILY_CAP)
    return Response(status_code=204)


@router.get("/usage", response_class=HTMLResponse, include_in_schema=False)
def usage_page(request: Request):
    if not get_settings().usage_view_password:
        raise HTTPException(404)
    if not usage.password_ok(request.headers.get("authorization")):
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
