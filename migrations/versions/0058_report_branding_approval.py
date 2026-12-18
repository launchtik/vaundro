"""Branded reports and approval before publishing (master plan step 77).

``report_settings``: one row per workspace, set by its owners: the logo (PNG or checked SVG, at most 200 KB), the
main colour and the footer line that the PDF, the Markdown download and shared pages carry, and whether reports
need a reviewer's approval before they can be marked published or shared.

``report_reviewers``: who may approve (members of the workspace; checked again when they approve).

``reports.approved_at``, ``approved_by``, ``approved_hash``: the approval of the report as it is now. Any later
change to its text, findings or quotes clears them (app/report_review.py), which sends it back to review.

Revision ID: 0058
Revises: 0057
Create Date: 2026-12-18
"""
from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE report_settings (
    workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    logo bytea CHECK (octet_length(logo) <= 204800),
    logo_type text CHECK (logo_type IN ('image/png', 'image/svg+xml')),
    brand_color text CHECK (brand_color ~ '^#[0-9a-f]{6}$'),
    footer text NOT NULL DEFAULT '' CHECK (length(footer) <= 200),
    approval_on boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by uuid REFERENCES users(id) ON DELETE SET NULL,
    CHECK ((logo IS NULL) = (logo_type IS NULL))
);

CREATE TABLE report_reviewers (
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (workspace_id, user_id)
);

ALTER TABLE reports ADD COLUMN approved_at timestamptz,
    ADD COLUMN approved_by uuid REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN approved_hash text;
"""

DOWNGRADE = """
ALTER TABLE reports DROP COLUMN approved_hash, DROP COLUMN approved_by, DROP COLUMN approved_at;
DROP TABLE report_reviewers;
DROP TABLE report_settings;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
