# Email

Vaundro sends no email until you set it up. With it set up, it sends:

- **Password reset links.** "Forgot your password?" on the log-in page sends a link that works once,
  for one hour. Using it logs the account out everywhere and deletes its API tokens (so does turning on
  two-factor sign-in, or `vaundro reset-password`). Without email, an administrator resets
  passwords with `vaundro reset-password EMAIL`.
- **An address check at sign-up.** A new account, from open sign-up or an invite link, confirms its address
  through a link (valid 3 days) before it can use the app or the API. Invite links are asked too, even ones that
  name the address: the inviting owner can copy the link, so it proves nothing about who reads that mailbox.
  Accounts made at `/setup` are not asked. `EMAIL_CHECK_SIGNUPS=false` turns the check off.
- **Billing notices** (hosted service only, `HOSTED=true`): to a workspace's owners 3 days before its
  free trial ends if it has no plan yet, and when Polar reports a failed payment. Each goes once per
  trial or billing period.

- **Comment notifications**, if the person wants them: when someone mentions them, replies in a
  discussion they wrote in, or makes them the owner of a decision note. See
  [Notifications by email](notifications.md).
- **Invitations**, when an owner invites someone by address and leaves "Email them" ticked: the invite
  link (it works once, for 14 days), or, for someone who already has an account on the server, a note that
  they were added. The owner sees the link on the Members page either way. A workspace sends at most 20 of
  these in 24 hours; past that the invite is still made and the owner sends the link themselves.
- **The research digest**, once a workspace owner turns it on (weekly or every two weeks). See
  [Notifications by email](notifications.md#the-research-digest).

Nothing else: no newsletters or marketing. Every email is plain text. Notification and digest emails
leave out comment text, highlight quotes and interview names unless a workspace owner allows them, and
each one has a link that stops that kind of email without signing in.

## Setting it up

Email needs an SMTP service and `BASE_URL` (links in emails always use `BASE_URL`, never the address a
request came in on). Set these on the server; the [configuration](configuration.md#email) page lists
them all.

```
BASE_URL=https://research.example.com
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=...
SMTP_PASSWORD=...
MAIL_FROM=Research <no-reply@research.example.com>
MAIL_REPLY_TO=support@example.com
```

Most services want you to prove you own the sending domain first, with DNS records (SPF, DKIM, and
often a return-path record) that they show you. Add those before sending, or mail lands in spam.

| Service | `SMTP_HOST` | `SMTP_USERNAME` | `SMTP_PASSWORD` |
|---|---|---|---|
| Resend | `smtp.resend.com` | `resend` | An API key with sending access |
| Postmark | `smtp.postmarkapp.com` | A server API token | The same server API token |
| Amazon SES | `email-smtp.REGION.amazonaws.com` | SMTP credentials made in the SES console (not your AWS keys) | |
| Your own mail server or relay | its host name | its user, if any | its password, if any |

### Hosts that block SMTP (Railway)

Some hosts block outgoing SMTP to stop spam: Railway allows it only on its Pro plan and above. There,
mail fails and the server log says "Could not send the email". With Resend, send over HTTPS instead:

```
MAIL_BACKEND=resend
RESEND_API_KEY=...        # or leave unset to use the key already in SMTP_PASSWORD
MAIL_FROM=Research <no-reply@research.example.com>   # required, on a domain verified in Resend
```

`SMTP_HOST` isn't needed then.

## How it's sent

Messages are sent after the change that caused them is saved, from a background thread, so a slow or
unreachable mail service never holds up a page. If sending fails, the server log says so (without the
recipient's address) and nothing is retried; the person can ask for a new link.

Reset and confirmation links are stored only as a SHA-256 hash, stop working once used, once a newer
link of the same kind is sent, or if the account's address changes. "Forgot your password?" answers
the same way whether or not an account uses the address, and accepts 5 requests per address and 30
per IP address in 15 minutes.
