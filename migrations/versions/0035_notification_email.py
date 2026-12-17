"""Email for mentions, replies and decision owners, per-person email settings, and the weekly digest
(app/notify_email.py, app/digest.py).

- notification_prefs: one row per person, made the first time it is needed. Which emails they want (mentions,
  replies, being made a decision note's owner, digests; all on until they turn one off), and email_key, a random
  key that signs the "stop these emails" links in their emails (so a link only ever works for its own person and
  kind of email, and needs no sign-in).
- digest_optouts: a person who stopped one workspace's digest but not the others.
- workspace_email_settings: what a workspace's owners chose. The digest is off until an owner turns it on; who gets
  it (everyone, owners and editors, or owners), every 7 or 14 days, on which weekday (0 = Monday). email_quotes:
  whether emails may show quotes, interview names and comment text (off: names of projects, tags, reports and
  decision notes, counts and links only). last_sent_on is the day the digest last went out (claimed with an
  UPDATE, so two servers never both send it).
- digest_sends: who got which digest (workspace, person, the day it went out), so nobody gets one twice.
- notifications.emailed_at: when the email about this inbox line went (NULL: no email, by choice or because email
  isn't set up). Also used to send at most one email per discussion every 15 minutes.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-17
"""
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE notification_prefs (
            user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            email_mention boolean NOT NULL DEFAULT true,
            email_reply boolean NOT NULL DEFAULT true,
            email_assigned boolean NOT NULL DEFAULT true,
            email_digest boolean NOT NULL DEFAULT true,
            email_key text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("""
        CREATE TABLE digest_optouts (
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, workspace_id)
        )""")
    op.execute("""
        CREATE TABLE workspace_email_settings (
            workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
            digest_enabled boolean NOT NULL DEFAULT false,
            digest_audience text NOT NULL DEFAULT 'everyone'
                CHECK (digest_audience IN ('everyone', 'editors', 'owners')),
            digest_every_days integer NOT NULL DEFAULT 7 CHECK (digest_every_days IN (7, 14)),
            digest_weekday integer NOT NULL DEFAULT 0 CHECK (digest_weekday BETWEEN 0 AND 6),
            email_quotes boolean NOT NULL DEFAULT false,
            last_sent_on date,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by uuid REFERENCES users(id) ON DELETE SET NULL
        )""")
    op.execute("""
        CREATE TABLE digest_sends (
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            period_key text NOT NULL,
            sent_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, user_id, period_key)
        )""")
    op.execute("ALTER TABLE notifications ADD COLUMN emailed_at timestamptz")


def downgrade():
    op.execute("ALTER TABLE notifications DROP COLUMN emailed_at")
    op.execute("DROP TABLE digest_sends")
    op.execute("DROP TABLE workspace_email_settings")
    op.execute("DROP TABLE digest_optouts")
    op.execute("DROP TABLE notification_prefs")
