"""Index the phone and contact lookups of duplicate matching.

Both read their whole table for every new business, so storing a large city took longer
than a worker job may run and the city was retried from the start each time. Built
concurrently so a running sweep keeps writing.

Revision ID: 9c4e2a7b5d10
Revises: 3b8d5f0a9c21
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "9c4e2a7b5d10"
down_revision: str | None = "3b8d5f0a9c21"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_businesses_phone ON businesses (phone)"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_contacts_value_lower "
            "ON contacts (lower(value))"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_contacts_value_lower")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_businesses_phone")
