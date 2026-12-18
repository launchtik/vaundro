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

Every change is written to the activity log of each workspace it touches (`member.added`,
`member.role_changed`, `member.removed`, `org_admin.added`, `org_admin.removed`), marked "via
organization admin".

A workspace drops off the page as soon as the plan stops covering it. When the plan ends, the page
closes; organization admins are kept for when a Business plan pays again.
