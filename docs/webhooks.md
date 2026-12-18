# Webhooks

A webhook is an address of yours that Vaundro calls when something happens in a workspace, so another tool
(Zapier, n8n, your own script) can react. Webhooks come with the Team and Business plans and with every
self-hosted install.

Workspace owners set them up under **Settings → Webhooks** (`/w/<workspace>/webhooks`). Each workspace can have
up to 10 addresses. Every change is written to the workspace's activity log.

## Events

| Event | Sent when |
| --- | --- |
| `interview.added` | An interview is added to a project: pasted, uploaded, imported or transcribed. |
| `highlight.tagged` | A tag is put on a highlight, by a person, an import or a [tagging rule](tag-rules.md). |
| `report.published` | An editor marks a report published (the button on the report). |
| `audit.event` | Anything is written to the workspace's activity log (audit streaming, below). |
| `ping` | Someone presses **Send a test** on the address's page. |

Pick the events each address gets when you add it, and change them later on its page.

## What a message holds

Messages carry ids, names and links, not research text:

```json
{
  "id": "evt_6f1c0f0f8b9a4e3c9a3b2d1e0f9a8b7c",
  "type": "highlight.tagged",
  "created_at": "2026-12-18T09:12:44.120391+00:00",
  "workspace": {"id": "…", "slug": "acme", "name": "Acme research"},
  "data": {
    "highlight": {"id": "…", "interview_id": "…", "start_ms": 734000,
                  "url": "https://app.example.com/p/…/h/…"},
    "tag": {"id": "…", "name": "Pricing"},
    "by_rule": true,
    "project": {"id": "…", "name": "Onboarding interviews", "url": "https://app.example.com/p/…"}
  }
}
```

- `interview.added` data: `interview` (id, title, participant, interview_date, source, url, and `api`, the
  path to fetch it with an [API token](api.md)) and `project`.
- `report.published` data: `report` (id, title, published_at, url) and `project`. The report's text is never sent.
- Links (`url`) are only filled in when the server has `BASE_URL` set; otherwise they are `null`.
- Interview text is never sent. A highlight's words are sent only when the owner ticked **Include highlight
  quotes** for that address.
- Events from private projects are only sent to addresses with **Also send events from private projects** ticked.
- The demo server sends nothing.

## Checking the signature

Each message is signed the [Standard Webhooks](https://www.standardwebhooks.com) way, so its libraries work.
The headers are:

- `webhook-id`: the message id (the same when a message is sent again)
- `webhook-timestamp`: seconds since 1970
- `webhook-signature`: `v1,<base64 signature>`
- `X-Vaundro-Event`: the event, for routing

The signature is HMAC-SHA256 of `"<webhook-id>.<webhook-timestamp>.<body>"`, keyed with the base64-decoded part
of your secret after `whsec_`. Your secret is shown once, when you add the address or replace the secret. Keep
it somewhere safe; Vaundro stores it encrypted with the server's `SECRET_KEY`.

```python
import base64, hashlib, hmac, time

def verified(secret: str, headers, body: bytes) -> bool:
    msg_id, ts = headers["webhook-id"], headers["webhook-timestamp"]
    if abs(time.time() - int(ts)) > 300:          # refuse old messages (replays)
        return False
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()
    want = "v1," + base64.b64encode(mac).decode()
    return any(hmac.compare_digest(want, s) for s in headers["webhook-signature"].split())
```

Check the raw body, before any JSON parsing. Use `webhook-id` to ignore a message you have already handled.

## Retries and turning off

Answer with any 2xx status within 10 seconds. Anything else (or no answer) is tried again after 1 minute,
5 minutes, 30 minutes, 2 hours, 6 hours, 1 day and 2 days, then marked failed. Redirects are not followed.

After 10 messages in a row fail for good, the address is turned off and its page says why. Turn it on again
from that page once your side is fixed. The page lists the last 50 messages with their status, and **Send again**
queues one again. Messages are kept for 30 days.

## Addresses Vaundro won't call

Addresses must use `https://`. Vaundro refuses private, loopback, link-local and other internal addresses, both
when you save the address and just before each send, so a name that later points inside a network is caught.

A self-hosted server can allow its own network (and plain `http://`) with `WEBHOOK_ALLOW_PRIVATE_URLS=true`.

## Audit streaming

Tick **An activity log entry is made** on an address to get every new activity log entry as it happens: sign-ins,
role changes, tokens made or revoked, exports, deletions and the rest. The message's `data.entry` holds the
entry as owners see it on the activity log page: `action`, `what` (its label), `at`, `actor_id`, `actor_email`,
`target`, `ip`, `details` and `workspace_entry` (false for account events such as signing in, which go to every
workspace the person belongs to). Messages are signed, retried and refused for private addresses like every
other event. The activity log itself stays the record; the stream is a copy for your own SIEM or log store.

On the hosted service audit streaming is part of the Business plan; the other events need Team or Business.

## Plans

When a hosted plan stops including webhooks, nothing is deleted. Addresses stay, but no new messages are queued.
Owners can still turn them off or remove them, and everything starts again when the plan includes webhooks.

Webhook addresses aren't part of a [workspace export](export-import.md): add them again on the new server.
