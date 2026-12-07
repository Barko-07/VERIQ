"""jobs.ref: indexed endpoint id for webhook deliveries (audit V20 follow-up)

Revision ID: d19e3f4a5b87
Revises: c08d2e3f4a76
Create Date: 2026-12-07

Delivery jobs queued before this revision have no ref and are not listed by
GET /v1/webhook-deliveries (they still run and can still be retried by id).
"""

import sqlalchemy as sa
from alembic import op

revision = "d19e3f4a5b87"
down_revision = "c08d2e3f4a76"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("ref", sa.String(64), nullable=True))
    op.create_index("ix_jobs_ref", "jobs", ["ref"])


def downgrade() -> None:
    op.drop_index("ix_jobs_ref", table_name="jobs")
    with op.batch_alter_table("jobs") as t:
        t.drop_column("ref")
