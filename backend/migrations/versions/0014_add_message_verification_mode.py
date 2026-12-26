"""add_message_verification_mode

Revision ID: 0014_add_message_verification_mode
Revises: 0013_add_intelligence_reports_and_summaries
Create Date: 2026-12-27 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_add_message_verification_mode"
down_revision: str | None = "0013_add_intelligence_reports_and_summaries"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("verification_mode", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "verification_mode")
