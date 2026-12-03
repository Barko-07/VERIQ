"""webhook endpoints belong to one mode (test or live)

Security fix: test-mode decisions were delivered to live webhook endpoints.

Revision ID: d53e2f4a6b32
Revises: c42d1e3f5a21
"""

import sqlalchemy as sa
from alembic import op

revision = "d53e2f4a6b32"
down_revision = "c42d1e3f5a21"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("webhook_endpoints", sa.Column("env", sa.String(length=8), nullable=False, server_default="live"))


def downgrade() -> None:
    with op.batch_alter_table("webhook_endpoints") as batch:
        batch.drop_column("env")
