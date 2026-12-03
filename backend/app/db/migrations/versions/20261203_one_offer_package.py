"""One package for everything: logo, website, development, hosting and deployment for 100 USD

Revision ID: 6b2d8e4f1a73
Revises: 4e1a7c9d2b36
Create Date: 2026-12-03 12:00:00+00:00

The starter price list (separate logo, website, redesign and SEO packages) is replaced by the
single package every email now offers. The price is in USD only, so the EUR column may be empty.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6b2d8e4f1a73"
down_revision: str | None = "4e1a7c9d2b36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PACKAGE = {
    "service": "all",
    "package": "Complete package",
    "description": (
        "Logo design with source files, website design with full source code, development, "
        "hosting and deployment"
    ),
    "price_usd": 100,
}


def upgrade() -> None:
    op.alter_column("pricing_packages", "price_eur", existing_type=sa.Numeric(10, 2),
                    nullable=True)  # fmt: skip
    op.execute("DELETE FROM pricing_packages")
    op.execute(
        sa.text(
            "INSERT INTO pricing_packages "
            "(id, service, package, description, price_usd, price_eur, price_gbp, sort_order) "
            "VALUES (gen_random_uuid(), :service, :package, :description, :price_usd, "
            "NULL, NULL, 0)"
        ).bindparams(**PACKAGE)
    )


def downgrade() -> None:
    # The old starter prices are not restored (`make seed` would add them back from an older
    # version); only the column constraint is put back.
    op.execute("UPDATE pricing_packages SET price_eur = price_usd WHERE price_eur IS NULL")
    op.alter_column("pricing_packages", "price_eur", existing_type=sa.Numeric(10, 2),
                    nullable=False)  # fmt: skip
