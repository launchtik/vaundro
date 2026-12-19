# Roles

Every member of a workspace has one of three built-in roles. An owner can also give someone another role on one
project, and on the hosted Business plan make named roles of their own.

| Role | Can |
|---|---|
| Owner | everything, including members, billing, AI settings, export and deleting the workspace |
| Editor | add and change interviews, highlights, tags, reports and decision notes |
| Viewer | read and search what they can see, and comment |

Private projects decide who can *see* a project ([private projects](hosted-guide.md#members-and-roles));
roles decide what someone may *change* in the projects they can see.

## A different role on one project

Open the project and expand **Roles on this project** (owners only). Pick a member and **viewer** or **editor**:

- An editor made a viewer on one project can read it but not change it, on every page, in the API and in AI
  features. Everywhere else they stay an editor.
- A viewer made an editor on one project can change that project only.
- **Use workspace role** takes it off again.

Owners always have every project; they can't be given a project role. A role on a private project doesn't let
someone see it: they also need to be among its people. Leaving the workspace takes away a person's project roles.

## Custom roles (Business)

On **Members**, under **Custom roles**, an owner makes a role with a name, for example "Researcher", and ticks what
it can change:

| Permission | Covers |
|---|---|
| interviews | adding, editing and deleting interviews: uploads, imports, recordings, corrections, redaction |
| highlights | making, editing, tagging and deleting highlights; project tags; accepting suggested tags |
| reports | writing, publishing and sharing reports |
| decisions | writing and changing decision notes |
| ai | running AI analysis: themes, summaries and questions |

Then choose the role in a member's role menu. Someone with a custom role reads everything they can see like a
viewer and changes only what the role lists, in every project. Workspace-wide settings (tags across the
workspace, tagging rules, collections, the recycle bin, members, integrations) stay with editors and owners, and
so do a project's own settings (its name, who can see it, deleting it). A role given on one project takes the
place of a custom role there.

Deleting a custom role makes its people viewers. Changing someone to owner, editor or viewer takes their custom
role away.

## How access is decided

Every page, API call and MCP tool goes through `auth.project_workspace_role` (pages via `web._project`, the API
via `deps.get_project`), which applies `auth.project_role`. A request's permission comes from its path
(`auth.area_for`); anything not listed there needs a full editor. The MCP server only reads, so roles never widen
it.

## When the plan changes

Roles on one project are on the Team and Business plans (`project_permissions`), custom roles on Business
(`custom_roles`). A smaller plan never opens anything up and never deletes a setting:

- A project role that **lowers** someone keeps working on every plan.
- A project role that **raises** a viewer to editor stops working without Team or Business; they are a viewer
  there until the plan has it again.
- Custom roles stop working without Business; their people are viewers until then.

Owners see what isn't applied on the Members page and in the project's roles. Making someone an editor on a
project, and making or changing custom roles, need the plan; taking roles off and deleting custom roles never do.

## Export and import

A workspace export keeps each project's roles (by email) and the custom roles with who has them. An import into
another server sets them again for the members it adds.
