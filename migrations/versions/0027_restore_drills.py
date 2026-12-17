"""Restore drills: the date an operator last restored a backup copy and checked it (docs/backups.md#restore-drill).

The drill runs on the operator's own computer, so the server can't see it happen. The operator records it on the
admin dashboard (/ops) or with `vaundro backup drill-done`, and the dashboard shows how long ago the last one was.
Only the date, who recorded it and, if given, which copy was restored: nothing from the copy itself.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-17
"""
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE restore_drills (
            id bigserial PRIMARY KEY,
            done_at timestamptz NOT NULL DEFAULT now(),
            copy_key text,
            recorded_by text
        )""")


def downgrade() -> None:
    op.execute("DROP TABLE restore_drills")
