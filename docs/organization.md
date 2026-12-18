# Organization admin (Business)

On the hosted service, a Business plan covers up to five workspaces. **Organization** (`/org`) is one
page to manage the people in all of them. It opens for the person who pays for the plan and for the
organization admins they add; anyone else gets "not found". Your account page links to it when you
can open it. Self-hosted servers have no plans, so the page isn't there.

## What it shows

- Every workspace the plan covers, and each person's role in each one.
- Who is in more than one of them.
- Open invite links in each workspace.
- The organization admins.
- A link to [Usage](#usage).

It never shows projects, interviews, highlights or any other research. An organization admin sees a
workspace's research only as a member of that workspace, under the usual roles, and private projects
stay private.

## What you can do there

- **Add someone to several workspaces at once**, with one role. They need an account on the server
  already; invite anyone else from a workspace's Members page. Each workspace's sign-in rules and the
  plan's limits still apply.
- **Change someone's role** in one workspace.
- **Remove someone from all of them.** A workspace keeps its last owner, and the person who pays stays
  an owner, as on the Members page; the page says which workspaces kept them.
- **Add or remove organization admins** (the person who pays only). An admin can step down.

## API tokens

**API tokens** (`/org/tokens`, linked from the Organization page) lists every API token held by people
and service accounts in the covered workspaces: whose it is, its name, scope and when it was last used.
**Revoke** stops a token at once. A token works in every workspace its account belongs to, so revoking
a person's token also stops it in workspaces outside the plan. Each revoke is written to the activity
log of every covered workspace the token's account belongs to (`token.revoked`, "via organization admin").

Every change is written to the activity log of each workspace it touches (`member.added`,
`member.role_changed`, `member.removed`, `org_admin.added`, `org_admin.removed`), marked "via
organization admin".

## Usage

**Usage** (`/org/usage`, linked from the Organization page and from each covered workspace's Usage page)
opens for the same people. It shows numbers only, never research:

- Transcription hours used and left this month across the plan, when they reset, and the hours each
  workspace used. Every covered workspace draws on the one pool, so the total is what each workspace's
  own Usage page shows. Hours a workspace used before it left the plan still count, on a line of their
  own; a workspace that was never on the plan never counts.
- Owners and editors, and viewers, in each workspace.
- API use: how many API tokens the people in these workspaces hold, how many were used in the last
  30 days, and the per-token limit. A token works in every workspace its owner belongs to, so it isn't
  split by workspace.
- Hours transcribed on the plan in each of the last six calendar months (UTC), in total and by
  workspace.
- AI calls in each workspace this month ([below](#ai-policy)).

A workspace drops off the page as soon as the plan stops covering it. When the plan ends, the page
closes; organization admins are kept for when a Business plan pays again.

## AI policy

Under **AI policy** on `/org`, the person who pays and the organization admins choose:

- **Allowed AI providers**: Anthropic, OpenAI or an OpenAI-compatible server, and Azure OpenAI.
- **Allowed AI servers**: the host names an OpenAI-compatible or Azure server may have, such as
  `llm.example.com`. Leave it empty to allow any.
- **Instructions for every AI answer**: added to every theme, summary, answer and evidence check in
  the plan's workspaces, before each workspace's own AI instructions. Up to 4,000 characters. Like the
  workspace's own instructions, they can't change the rules that keep answers to quoted interview
  material.

A workspace on the plan can't save AI settings outside the policy; it gets a message naming what is
allowed. Settings saved before the policy are left as they are, so check each workspace's AI settings
after tightening it. A change is written to the activity log of every workspace the plan covers
(`org_ai_policy.changed`).

The [Usage](#usage) page (`/org/usage`) also counts the AI calls in each workspace since the start of the month (UTC):
themes, summaries, answers, answers across projects, evidence checks and tag suggestion runs. It counts
the results the workspaces keep, so a deleted result isn't counted.

## Security alerts

Each workspace's owners get an inbox line and an email (when email is set up) when:

- one person opens many interviews in a short time (50 in 60 minutes by default),
- one person exports the workspace several times (3 in 24 hours by default),
- someone in the workspace makes an API token,
- someone signs in from a device they haven't used in the last 180 days,
- someone turns two-factor sign-in off, or it is reset for them,
- someone joins from outside the expected email domains (the workspace's sign-in rule domains, or a
  list set on the alerts page).

An alert about the same person and kind isn't repeated within its window. Owners change the limits or
turn alerts off under **Security alerts** in workspace settings (`/w/{slug}/security-alerts`), where
the latest alerts are listed. Alerts are built only from the activity log and the interview access
log; nothing new is tracked. Security alerts and the AI policy come with the Business plan.
## Templates

**Organization > Templates** (`/org/templates`) lets you reuse one workspace's set-up in the others.

- **Save a template** from a workspace the plan covers. It takes the workspace's tags (not tags kept
  in one project), its own research question templates and its report templates for the whole
  workspace (not ones kept in one project, so nothing from a private project leaves it). You need to be
  a member of that workspace, so a template never shows you anything its members can't already see.
- **Add a template** to any covered workspace, or type a project name to make a new project there and
  add the tags and report templates to that project only. Question templates always go to the whole
  workspace.
- Adding only fills in what's missing. A tag or report template whose name the workspace already has
  (in any case) is left as it is, so adding the same template twice changes nothing. Nothing is
  renamed, changed or removed. A workspace at its limit for question templates (50) or report
  templates (100) gets as many as fit, and the page says how many were left out.
- **Delete a template** when you no longer need it. Workspaces keep what it added.

Saving and deleting are written to every covered workspace's activity log (`org_template.saved`,
`org_template.deleted`); adding is written to the workspace it changed (`org_template.applied`, with
the counts). Templates belong to the organization, not to one workspace, so a workspace export
doesn't include them; the tags and templates they added are exported as usual.
