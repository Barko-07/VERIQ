"""idempotency keys are unique per tenant AND environment (test/live)

Security fix: with (tenant_id, idempotency_key) a test-mode key replaying a live session's
Idempotency-Key received that live session and its client token.

Revision ID: c42d1e3f5a21
Revises: b31f0c2d9e10
"""

from alembic import op

revision = "c42d1e3f5a21"
down_revision = "b31f0c2d9e10"
branch_labels = None
depends_on = None

OLD_PG_NAME = "verification_sessions_tenant_id_idempotency_key_key"  # Postgres' automatic name
# Lets batch mode on SQLite address the original unnamed constraint.
CONVENTION = {"uq": "uq_%(table_name)s_%(column_0_name)s_%(column_1_name)s"}
OLD_SQLITE_NAME = "uq_verification_sessions_tenant_id_idempotency_key"


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.drop_constraint(OLD_PG_NAME, "verification_sessions", type_="unique")
        op.create_unique_constraint("uq_session_idempotency", "verification_sessions", ["tenant_id", "env", "idempotency_key"])
        return
    with op.batch_alter_table("verification_sessions", recreate="always", naming_convention=CONVENTION) as batch:
        batch.drop_constraint(OLD_SQLITE_NAME, type_="unique")
        batch.create_unique_constraint("uq_session_idempotency", ["tenant_id", "env", "idempotency_key"])


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.drop_constraint("uq_session_idempotency", "verification_sessions", type_="unique")
        op.create_unique_constraint(OLD_PG_NAME, "verification_sessions", ["tenant_id", "idempotency_key"])
        return
    with op.batch_alter_table("verification_sessions", recreate="always") as batch:
        batch.drop_constraint("uq_session_idempotency", type_="unique")
        batch.create_unique_constraint(OLD_SQLITE_NAME, ["tenant_id", "idempotency_key"])
