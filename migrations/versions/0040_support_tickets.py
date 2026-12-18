"""Support requests (master plan step 37a): a customer opens one in the app, the operator answers on /ops.

``support_tickets`` holds the request: who opened it, the workspace it's about (optional), a category, a subject,
its status (open: we owe a reply; waiting: we answered and wait on the customer; resolved) and the reply deadline
(``reply_due_at``, set while we owe a reply). ``reminded_at`` is for the reply reminder (step 31): when a
reminder about the current deadline went out, so it goes once. ``support_messages`` is the conversation, in the
customer's and the operator's own words only: nothing from a workspace's research is ever copied in.
``support_templates`` are the operator's saved replies.

A ticket goes with its account (CASCADE): it holds that person's words. It outlives its workspace (SET NULL).

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-18
"""
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE support_tickets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    number bigserial NOT NULL UNIQUE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace_id uuid REFERENCES workspaces(id) ON DELETE SET NULL,
    category text NOT NULL CHECK (category IN ('ai', 'transcription', 'billing', 'account', 'other')),
    subject text NOT NULL CHECK (length(subject) BETWEEN 1 AND 200),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'waiting', 'resolved')),
    priority boolean NOT NULL DEFAULT false,
    reply_due_at timestamptz,
    reminded_at timestamptz,
    last_customer_at timestamptz,
    last_operator_at timestamptz,
    resolved_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (status = 'open' OR reply_due_at IS NULL)
);
CREATE INDEX support_tickets_user_idx ON support_tickets (user_id, updated_at DESC);
CREATE INDEX support_tickets_due_idx ON support_tickets (reply_due_at) WHERE status = 'open';
CREATE INDEX support_tickets_workspace_idx ON support_tickets (workspace_id) WHERE status <> 'resolved';

CREATE TABLE support_messages (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id uuid NOT NULL REFERENCES support_tickets(id) ON DELETE CASCADE,
    author text NOT NULL CHECK (author IN ('customer', 'operator')),
    author_email text,
    body text NOT NULL CHECK (length(body) BETWEEN 1 AND 20000),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX support_messages_ticket_idx ON support_messages (ticket_id, created_at);

CREATE TABLE support_templates (
    id bigserial PRIMARY KEY,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    body text NOT NULL CHECK (length(body) BETWEEN 1 AND 20000),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO support_templates (name, body) VALUES
('Looking into it', 'Thanks for writing in. I''m looking into this now and will write again here as soon as I know more.'),
('AI key or credit', 'Thanks for the details. This error comes from your AI provider, not from Vaundro: the key in the workspace''s AI settings was refused, or its account has no credit left. Could you check the key and the billing page in your provider''s dashboard, then try again? The help page has the steps: /help#ai-no-credit'),
('Recording format', 'Thanks for sending this. The recording couldn''t be read as audio. Could you export it again as MP3, M4A or WAV and upload that? If it fails again, tell me the file type and roughly how long it is.'),
('Need more details', 'Thanks for writing in. To find out what happened, could you tell me what you clicked just before the error, the exact words of the message, and roughly what time it was?'),
('Fixed, please check', 'This should be fixed now. Could you try again and tell me whether it works? If I don''t hear back in a week, I''ll mark this request as resolved.');
"""

DOWNGRADE = """
DROP TABLE support_templates;
DROP TABLE support_messages;
DROP TABLE support_tickets;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
