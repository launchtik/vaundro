"""Comments, @mentions and the notification inbox (app/comments.py).

- comments: a comment on one highlight, interview (transcript), report or decision note of a project. Exactly one of
  the four target columns is set, and the comment goes when its target does. parent_id makes it a reply; replies are
  one level deep (a reply to a reply hangs off the same top comment). author_id is NULL once the account is deleted
  (shown as "Former member"). A deleted comment that has replies keeps its row with deleted_at set and an empty body,
  so the replies still read in order; one without replies is removed.
- comment_mentions: who a comment @mentions. Only people who could see the project when it was written.
- notifications: the in-app inbox. kind is mention, reply (to a comment you wrote or replied to) or assigned (you were
  made a decision note's owner). Each points at the comment or decision it is about and goes with it. read_at NULL
  means unread. The inbox only ever shows rows for projects the person can still see.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-17
"""
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE comments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            highlight_id uuid REFERENCES highlights(id) ON DELETE CASCADE,
            transcript_id uuid REFERENCES transcripts(id) ON DELETE CASCADE,
            report_id uuid REFERENCES reports(id) ON DELETE CASCADE,
            decision_id uuid REFERENCES decisions(id) ON DELETE CASCADE,
            parent_id uuid REFERENCES comments(id) ON DELETE CASCADE,
            author_id uuid REFERENCES users(id) ON DELETE SET NULL,
            body text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            edited_at timestamptz,
            deleted_at timestamptz,
            CHECK (num_nonnulls(highlight_id, transcript_id, report_id, decision_id) = 1)
        )""")
    for col in ("highlight_id", "transcript_id", "report_id", "decision_id"):
        op.execute(f"CREATE INDEX comments_{col} ON comments ({col}, created_at) WHERE {col} IS NOT NULL")
    op.execute("CREATE INDEX comments_parent ON comments (parent_id) WHERE parent_id IS NOT NULL")
    op.execute("CREATE INDEX comments_project ON comments (project_id, created_at)")
    op.execute("""
        CREATE TABLE comment_mentions (
            comment_id uuid NOT NULL REFERENCES comments(id) ON DELETE CASCADE,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            PRIMARY KEY (comment_id, user_id)
        )""")
    op.execute("""
        CREATE TABLE notifications (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('mention', 'reply', 'assigned')),
            comment_id uuid REFERENCES comments(id) ON DELETE CASCADE,
            decision_id uuid REFERENCES decisions(id) ON DELETE CASCADE,
            actor_id uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            read_at timestamptz,
            CHECK (num_nonnulls(comment_id, decision_id) = 1)
        )""")
    op.execute("CREATE INDEX notifications_user ON notifications (user_id, created_at DESC)")
    op.execute("CREATE INDEX notifications_unread ON notifications (user_id) WHERE read_at IS NULL")


def downgrade():
    op.execute("DROP TABLE notifications")
    op.execute("DROP TABLE comment_mentions")
    op.execute("DROP TABLE comments")
