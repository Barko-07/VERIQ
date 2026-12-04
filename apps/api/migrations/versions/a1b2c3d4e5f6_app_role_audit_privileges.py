"""app role may only append to audit_events (audit V10/V18)

Revision ID: a1b2c3d4e5f6
Revises: f75a6b7c8d54
Create Date: 2026-12-03

Postgres only, and only if the veriq_app role exists (created by
deploy/postgres-init/01-app-role.sh). Also grants on tables that existed before the role.
"""

from alembic import op

revision = "a1b2c3d4e5f6"
down_revision = "f75a6b7c8d54"
branch_labels = None
depends_on = None

_APP = "veriq_app"


def _has_role() -> bool:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return False
    return bind.exec_driver_sql(f"SELECT 1 FROM pg_roles WHERE rolname = '{_APP}'").scalar() is not None


def upgrade() -> None:
    if not _has_role():
        return
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {_APP}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {_APP}")
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON audit_events FROM {_APP}")
    op.execute(f"REVOKE ALL ON alembic_version FROM {_APP}")
    op.execute(f"GRANT SELECT ON alembic_version TO {_APP}")


def downgrade() -> None:
    if not _has_role():
        return
    op.execute(f"GRANT UPDATE, DELETE ON audit_events TO {_APP}")
