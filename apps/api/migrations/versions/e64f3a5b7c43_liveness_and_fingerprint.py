"""liveness challenge state and document fingerprint on sessions

Revision ID: e64f3a5b7c43
Revises: d53e2f4a6b32
"""

import sqlalchemy as sa
from alembic import op

revision = "e64f3a5b7c43"
down_revision = "d53e2f4a6b32"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("verification_sessions", sa.Column("liveness_state", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("verification_sessions", sa.Column("liveness_version", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("verification_sessions", sa.Column("doc_fingerprint", sa.String(length=64), nullable=True))
    op.create_index("ix_verification_sessions_doc_fingerprint", "verification_sessions", ["doc_fingerprint"])


def downgrade() -> None:
    op.drop_index("ix_verification_sessions_doc_fingerprint", table_name="verification_sessions")
    with op.batch_alter_table("verification_sessions") as batch:
        batch.drop_column("doc_fingerprint")
        batch.drop_column("liveness_version")
        batch.drop_column("liveness_state")
