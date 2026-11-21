"""leads whose only email is a publisher inbox are not prospects

Revision ID: 4c1e7b9a2d63
Revises: 2508611dc76b
Create Date: 2026-11-21 18:00:00+00:00

Data only. A subscription or newsletter inbox (premiumsubs@ on a news site) means the site is a
publisher, not a business that needs a website. Such leads that are still being worked (not
sent) move to "Not useful" (low intent) and their pending drafts are superseded.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "4c1e7b9a2d63"
down_revision: str | None = "2508611dc76b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Same list as contact_enrichment.extract.PUBLISHER_LOCALPARTS (a migration must not import app code).
PUBLISHER = (
    "premiumsubs", "subs", "subscriptions", "subscription", "subscribe", "subscribers",
    "newsletter", "newsletters", "digitalsubs", "printsubs", "readers", "readerservices",
)  # fmt: skip
WORKING = ("discovered", "qualified", "contact_found", "audited", "branded", "built",
           "qa_passed", "needs_review", "awaiting_approval", "paused_budget")  # fmt: skip
REASON = "not useful: low intent (not a prospect: publisher inbox)"


def upgrade() -> None:
    locals_ = ", ".join(f"'{p}'" for p in PUBLISHER)
    working = ", ".join(f"'{w}'" for w in WORKING)
    leads = (
        "SELECT l.id FROM leads l JOIN contacts c ON c.business_id = l.business_id "
        f"AND c.type = 'email' WHERE lower(split_part(c.value, '@', 1)) IN ({locals_}) "
        f"AND l.status::text IN ({working})"
    )
    op.execute(
        "UPDATE proposals SET approval_status = 'superseded' "
        f"WHERE approval_status IN ('pending', 'draft') AND lead_id IN ({leads})"
    )
    op.execute(
        "UPDATE leads SET status = 'not_useful', not_useful_reason = 'low_intent', "
        f"status_reason = '{REASON}' WHERE id IN ({leads})"
    )


def downgrade() -> None:
    # Moving a publisher back into the working queues is not wanted; nothing to undo.
    pass
