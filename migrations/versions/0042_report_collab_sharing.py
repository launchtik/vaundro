"""Reports that several people edit, report templates, and links that share a report outside the workspace
(master plan steps 42 and 43).

Editing together (app/reports.py): ``reports.edited`` keeps, for each section, who last changed it and when
({"summary": {"by": user id, "at": ISO time}}), and findings get ``updated_by``/``updated_at``. Saving compares the
text the editor started from with what is there now, field by field, so two people editing at once never
overwrite each other (app/reports.py ``save``).

``report_templates``: built-in templates live in the code; these are a workspace's own (plan feature
``report_templates``). ``project_id`` NULL is for every project; set, the template is seen only in that project
(a template saved from a private project's report stays inside it).

``report_shares`` (plan feature ``report_sharing``, app/report_shares.py): a link to one report for people outside
the workspace. Only the sha256 of its token is kept. ``workspaces.report_sharing`` is the owner's switch, off by
default; a link works only while that is on, the plan includes sharing, the link isn't revoked or expired, and the
report still exists. ``revoked_reason`` says why a link stopped: owner (someone revoked it), plan (the plan no
longer includes sharing), sharing_off (an owner turned sharing off), deleted (the report went to the recycle bin).
``report_share_views`` is every view of a shared report: when, which link, and a visitor key (a keyed hash of the
address and browser, so repeat visits can be told apart without keeping either). No foreign key to the link, so
the log outlives it; it goes with its workspace.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-18
"""
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE reports ADD COLUMN edited jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE reports ADD COLUMN updated_by uuid REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE report_findings ADD COLUMN updated_by uuid REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE report_findings ADD COLUMN updated_at timestamptz;
ALTER TABLE workspaces ADD COLUMN report_sharing boolean NOT NULL DEFAULT false;

CREATE TABLE report_templates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    project_id uuid REFERENCES projects(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    description text NOT NULL DEFAULT '' CHECK (length(description) <= 500),
    sections jsonb NOT NULL DEFAULT '{}'::jsonb,
    findings jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX report_templates_ws_idx ON report_templates (workspace_id, lower(name));

CREATE TABLE report_shares (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    report_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    token_hash text NOT NULL UNIQUE,
    label text NOT NULL DEFAULT '' CHECK (length(label) <= 120),
    password_hash text,
    show_names boolean NOT NULL DEFAULT false,
    expires_at timestamptz,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz,
    revoked_by uuid REFERENCES users(id) ON DELETE SET NULL,
    revoked_reason text CHECK (revoked_reason IN ('owner', 'plan', 'sharing_off', 'deleted')),
    failed_tries integer NOT NULL DEFAULT 0,
    locked_until timestamptz,
    views integer NOT NULL DEFAULT 0,
    last_viewed_at timestamptz,
    CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL))
);
CREATE INDEX report_shares_report_idx ON report_shares (report_id, created_at DESC);
CREATE INDEX report_shares_live_idx ON report_shares (workspace_id) WHERE revoked_at IS NULL;

CREATE TABLE report_share_views (
    id bigserial PRIMARY KEY,
    share_id uuid NOT NULL,
    report_id uuid NOT NULL,
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    visitor text NOT NULL,
    viewed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX report_share_views_share_idx ON report_share_views (share_id, viewed_at DESC);
CREATE INDEX report_share_views_ws_idx ON report_share_views (workspace_id, viewed_at DESC);
"""

DOWNGRADE = """
DROP TABLE report_share_views;
DROP TABLE report_shares;
DROP TABLE report_templates;
ALTER TABLE workspaces DROP COLUMN report_sharing;
ALTER TABLE report_findings DROP COLUMN updated_at;
ALTER TABLE report_findings DROP COLUMN updated_by;
ALTER TABLE reports DROP COLUMN updated_by;
ALTER TABLE reports DROP COLUMN edited;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
