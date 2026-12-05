"""Reports on city guides, for the people who review them.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "guide_reports",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("city_id", sa.String(60), nullable=False),
        sa.Column("item_name", sa.String(200), nullable=False),
        sa.Column("issue", sa.String(16), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("citation_id", sa.String(20), nullable=True),
        sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_guide_reports_city_open", "guide_reports", ["city_id", "resolved_at"])


def downgrade() -> None:
    op.drop_index("ix_guide_reports_city_open", table_name="guide_reports")
    op.drop_table("guide_reports")
