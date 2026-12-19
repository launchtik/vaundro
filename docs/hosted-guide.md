# Using Vaundro on app.vaundro.com

This page is for people who use the hosted service. If you run Vaundro on your own server,
start with [installation.md](installation.md) instead. The hosted plans open on 7 January 2027;
until then this page describes how the service works, so you know what to expect.

- [Sign up and the free trial](#sign-up-and-the-free-trial)
- [Plans and limits](#plans-and-limits)
- [Paying, invoices and cancelling](#paying-invoices-and-cancelling)
- [When a plan ends or gets smaller](#when-a-plan-ends-or-gets-smaller)
- [Members and roles](#members-and-roles)
- [Two-factor sign-in and sign-in rules](#two-factor-sign-in-and-sign-in-rules)
- [AI on your own key](#ai-on-your-own-key)
- [Recordings](#recordings)
- [Export, move and delete](#export-move-and-delete)
- [Help and support](#help-and-support)

## Sign up and the free trial

Create an account at https://app.vaundro.com/signup with your email address and a password.
Vaundro emails you a link to confirm the address. Then create a workspace: one workspace holds
one team's projects, members and plan.

The first workspace you make gets a 14-day free trial. No card is needed; workspaces you make
after that start without one. The trial has the Team plan's
features and member limits, and 2 hours of transcription. Three days before it ends, the
workspace's owners get an email. If no plan is chosen by then, the workspace becomes read-only
(see [below](#when-a-plan-ends-or-gets-smaller)). Nothing is deleted.

To see how far you are, open the workspace's **Usage** page: hours transcribed this month,
recordings waiting, editors and viewers, open invites, the API limit and the hours transcribed in
each of the last six months. On Business, the payer and organization admins also see
[usage across all the plan's workspaces](organization.md#usage) at **Organization → Usage**.

## Plans and limits

| | Starter | Team | Business |
|---|---|---|---|
| Monthly | $29 | $89 | $199 |
| Yearly | $290 | $890 | $1,990 |
| Workspaces | 1 | 1 | up to 5 |
| Editors | 3 | any number | any number |
| Viewers | free, any number | free, any number | free, any number |
| Transcription | 10 hours a month | 40 hours a month | 150 hours a month, shared by its workspaces |
| API and MCP requests | 60 a minute | 120 a minute | 300 a minute |

Editors are owners and editors. Viewers can read and search but not change anything,
and they never count toward a plan.

Every plan includes highlights, tags, search, reports, decision notes, AI on your own key, the
MCP server, the API, imports, the activity and access logs, the recycle bin, workspace export
and deletion. Team and Business add:

- private projects
- comments, @mentions and the inbox
- questions across projects and evidence checks with AI
- decision tracking (owners, the Implemented status, new evidence since the decision)
- version history for reports and decision notes
- the weekly research digest
- filters and CSV download for the logs
- sign-in rules (required two-factor sign-in, allowed email domains)

A locked control shows a small "Team plan" note beside it.

Business is for several products or clients: one plan covers up to five workspaces, which
share its 150 hours. Its payer manages people across them on one page
([organization admin](organization.md)), and owners can set [retention rules](retention.md). Single
sign-on is planned for Business and not built yet; the [roadmap](https://vaundro.com/roadmap) shows where it stands.

Hours reset each month on the day your billing period started, yearly plans included. A
failed or stopped recording uses no time. Deleting a transcript gives no time back.

## Paying, invoices and cancelling

Payments go through [Polar](https://polar.sh), which acts as the seller and handles tax and
card details. Vaundro never sees your card.

On the workspace's **Billing** page an owner can:

- pick a plan, monthly or yearly, and pay at Polar's checkout (Business is set up with us
  directly: use its Contact us link)
- see the payments made, and download an invoice for each (Polar asks for a billing name and
  address first)
- move to another plan or between monthly and yearly with **Change plan**, which first shows
  what the new plan changes in the workspace
- open **Manage billing**, Polar's own page, to change the card or the billing address
- cancel, or undo a cancel

Only the person who pays can change or cancel the plan. When the plan gets bigger, Polar
charges the difference for the rest of the period; when it gets smaller, the difference is
kept as a credit on your Polar balance for the next payments, not refunded to the card.

Your account page (your name, top right) lists every workspace you belong to with links to
its plan, payments, usage, members, export, recycle bin and deletion, so each of these is
one click from one place.

A cancel always waits until the end of the period you paid for; the workspace works normally
until then. If a renewal payment fails, the workspace keeps working with a warning while Polar
tries the card again, and the owners get an email.

Prices on Billing are Polar's, so they include any sales tax.

## When a plan ends or gets smaller

Vaundro never deletes your research because of a plan change, and never shows anyone more
than they could see before.

- **Trial or plan ended**: the workspace is read-only. Everyone can still sign in, read
  and search. Owners can still export, manage members and billing, change the AI key and
  delete the workspace. Choose a plan and everything is writable again.
- **More editors than the new plan allows**: an owner chooses who stays an editor (Billing,
  Choose who stays active). Everyone else becomes a viewer for now and gets their role back by
  themselves when the plan has room again. Nobody is removed.
- **From Team to Starter**: private projects stay private and their people keep access. Making
  a project private, or adding people to one, needs Team again. A project role that makes
  someone a viewer on one project keeps working; one that makes a viewer an editor waits for
  Team again.
- **From Business to Team**: custom roles stop working and their people are viewers until the
  workspace is on Business again. The roles themselves are kept.
- **From Business to Team** (more workspaces): the plan covers one workspace (the one the payer picks with
  Cover this workspace, otherwise the oldest). The others are read-only, with everything kept.
- **Fewer hours**: existing transcripts stay; new recordings wait for next month's hours or a
  bigger plan.

## Members and roles

On **Members**, owners invite people by email address or with a link. With "Email the invite"
ticked, Vaundro sends the link; someone who already has an account is added straight away.
A workspace can email 20 invites a day; past that, copy the link and send it yourself.

| Role | Can |
|---|---|
| Owner | everything, including members, billing, AI settings, export and deleting the workspace |
| Editor | add and change interviews, highlights, tags, reports and decision notes |
| Viewer | read and search what they can see, and comment on Team and Business; free on every plan |

A workspace needs at least one owner. Owners can change roles and remove people; anyone can
leave.

On Team and Business an owner can also give someone another role on one project (open the project,
**Roles on this project**), and on Business make named roles such as "Researcher" that can change
only some things (Members, **Custom roles**). See [roles](roles.md).

## Two-factor sign-in and sign-in rules

Under **Account**, Two-factor sign-in, scan the code with an authenticator app (any app that
makes 6-digit codes, such as Google Authenticator, 1Password or Aegis). You get 10 recovery
codes, each usable once. Keep them somewhere apart from your phone.

If you lose the phone, type a recovery code where the log-in page asks for the 6-digit code.
If you have none left, write to support (below).

On Team and Business, owners can require two-factor sign-in for the workspace, and limit who
can join to email addresses at the company's domains (Workspace settings, Sign-in rules).
Members without two-factor sign-in are sent to their Account page until they turn it on.

Also under Account: the devices you are signed in on (log out one, or every other one), your
password, and API tokens. Sign-ins end after 2 hours without activity and after 30 days at
most.

## AI on your own key

Vaundro doesn't sell AI and has no AI credits. An owner adds a key under the workspace's
**AI settings**: Anthropic, OpenAI, Azure OpenAI, or another OpenAI-compatible service. The key
is stored encrypted and only its last four characters are shown. Your provider bills you
directly.

The hosted service can't reach a model on your own computer or company network. For a fully
local model, [self-host](installation.md) instead.

Every quote an AI answer gives is checked against your transcripts, and the answer says how many
it couldn't find.

## Recordings

Upload audio or video on a project page to turn it into a transcript with speakers told apart.
On the hosted service a file can be up to 100 MB and 2 hours long. An hour of video is often
several hundred MB; the audio of the same call (`.m4a` or `.mp3`) is usually 30 to 60 MB, so
upload the audio where you can.

The recording is deleted once its transcript is made. If it doesn't fit in the hours left
this month, it is kept, with a note saying so, and transcribed by itself once there is time, or you can remove
it.

Transcript files (`.vtt`, `.srt`, `.docx`, `.txt`, `.md`, `.json`, `.csv`, up to 5 MB each) and
pasted text use no transcription time. [imports.md](imports.md) covers each call recorder and
Dovetail.

## Export, move and delete

- **Export**: owners download the whole workspace as a zip from Workspace settings, Export:
  transcripts, highlights, tags, reports, decision notes, comments, saved AI results and members.
  It never contains AI keys, passwords or tokens. Export works on every plan, also when the
  workspace is read-only.
- **Move**: that zip imports into a new, empty workspace on any Vaundro, hosted or your own
  server ([export-import.md](export-import.md)).
- **Recycle bin**: deleted projects, interviews, highlights, tags, reports and decision notes
  stay in the workspace's recycle bin for 30 days and can be restored whole.
- **Delete a workspace**: Workspace settings, Delete this workspace. This doesn't cancel its
  plan; cancel on Billing first.
- **Delete your account**: Account, Delete account. While you pay for a plan that will renew,
  cancel it first. A workspace where you are the only owner but others are members has to get
  another owner, or be deleted, first.

What stays after deletion: the activity and access logs keep their entries (email addresses,
IP addresses and transcript titles, never transcript text) for at least a year. The
[data page](https://vaundro.com/data) explains this and the rest of how your data is handled.

## Help and support

When something fails (an AI key is refused, a recording can't be transcribed), the message on
the page says what it means and what to try. All of these explanations are on one page,
https://app.vaundro.com/help.

Signed in, open a request at https://app.vaundro.com/support. The form shows the matching help
topics first. A request holds only what you write; nothing from your workspaces is attached.
Replies come by email with a link back to the request, and every request and reply stays on
the Support page. You can also write to hello@vaundro.com. Security problems go to
security@vaundro.com ([SECURITY.md](../SECURITY.md)).

More questions are answered in the [FAQ](faq.md).
