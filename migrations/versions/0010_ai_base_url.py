"""AI on an OpenAI-compatible server (Ollama, vLLM, LM Studio, OpenAI …) or Azure OpenAI.

base_url: the server (provider 'openai') or the Azure resource endpoint (provider 'azure').
api_version: Azure only, for the older deployment URLs; NULL uses Azure's v1 API. Both NULL for Anthropic.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-14
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE workspace_ai_settings ADD COLUMN base_url text, ADD COLUMN api_version text")


def downgrade() -> None:
    op.execute("ALTER TABLE workspace_ai_settings DROP COLUMN base_url, DROP COLUMN api_version")
