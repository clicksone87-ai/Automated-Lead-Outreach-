"""Platform businesses were named "label (source)", which showed on their logos and previews.

The shown name drops the internal source tag; normalized_name keeps it, so fuzzy matching
behaves as before.

Revision ID: 3b8d5f0a9c21
Revises: 7e2a9c4b1d58
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "3b8d5f0a9c21"
down_revision: str | None = "7e2a9c4b1d58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        r"""
        UPDATE businesses
           SET name = btrim(regexp_replace(name, '\s*\([a-z0-9_]+\)$', ''))
         WHERE registry_source LIKE 'handle:%'
           AND name ~ '\([a-z0-9_]+\)$'
           AND btrim(regexp_replace(name, '\s*\([a-z0-9_]+\)$', '')) <> ''
        """
    )


def downgrade() -> None:
    op.execute(
        r"""
        UPDATE businesses
           SET name = name || ' (' || substr(registry_source, 8) || ')'
         WHERE registry_source LIKE 'handle:%'
           AND name !~ '\([a-z0-9_]+\)$'
        """
    )
