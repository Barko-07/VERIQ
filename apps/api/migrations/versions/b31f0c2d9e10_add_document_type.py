"""add document_type to verification_sessions

Revision ID: b31f0c2d9e10
Revises: a24c9717924c
"""

import sqlalchemy as sa
from alembic import op

revision = "b31f0c2d9e10"
down_revision = "a24c9717924c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("verification_sessions", sa.Column("document_type", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("verification_sessions", "document_type")
