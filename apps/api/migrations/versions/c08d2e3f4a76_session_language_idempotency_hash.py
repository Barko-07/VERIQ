"""session language and idempotency request hash (audit V17)

Revision ID: c08d2e3f4a76
Revises: b97c1d2e3f65
Create Date: 2026-12-07
"""

import sqlalchemy as sa
from alembic import op

revision = "c08d2e3f4a76"
down_revision = "b97c1d2e3f65"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("verification_sessions", sa.Column("idempotency_hash", sa.String(64), nullable=True))
    op.add_column("verification_sessions", sa.Column("language", sa.String(8), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("verification_sessions") as t:
        t.drop_column("language")
        t.drop_column("idempotency_hash")
