"""status/decision fit "resubmission_required" (session lifecycle)

Revision ID: b97c1d2e3f65
Revises: a1b2c3d4e5f6
Create Date: 2026-12-07
"""

import sqlalchemy as sa
from alembic import op

revision = "b97c1d2e3f65"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("verification_sessions") as t:
        t.alter_column("status", type_=sa.String(32), existing_type=sa.String(16), existing_nullable=False)
        t.alter_column("decision", type_=sa.String(32), existing_type=sa.String(16), existing_nullable=True)


def downgrade() -> None:
    with op.batch_alter_table("verification_sessions") as t:
        t.alter_column("status", type_=sa.String(16), existing_type=sa.String(32), existing_nullable=False)
        t.alter_column("decision", type_=sa.String(16), existing_type=sa.String(32), existing_nullable=True)
