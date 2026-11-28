"""trash for deleted leads; the Mailpit sandbox is gone

Revision ID: 7e2a9c4b1d58
Revises: 4c1e7b9a2d63
Create Date: 2026-11-28 09:00:00+00:00

Leads deleted by a person go to the trash (`trashed_at`, `trashed_from` to restore them) and are
purged after 15 days.

The system runs live now, so the Mailpit sandbox is removed. A message it captured was never
delivered: it is deleted with the replies, deal, outreach lock and cooldown it caused, and its
lead goes back to the Approval queue so a person approves the real email.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7e2a9c4b1d58"
down_revision: str | None = "4c1e7b9a2d63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SANDBOX_LEADS = (
    "SELECT p.lead_id FROM messages m JOIN proposals p ON p.id = m.proposal_id WHERE m.sandbox"
)


def upgrade() -> None:
    op.add_column("leads", sa.Column("trashed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("leads", sa.Column("trashed_from", sa.String(30), nullable=True))
    op.create_index("ix_leads_trashed_at", "leads", ["trashed_at"])

    op.execute(f"CREATE TEMP TABLE sandbox_leads AS {SANDBOX_LEADS}")
    op.execute(
        "DELETE FROM replies WHERE message_id IN (SELECT id FROM messages WHERE sandbox) "
        "OR lead_id IN (SELECT lead_id FROM sandbox_leads)"
    )
    op.execute(
        "DELETE FROM deals WHERE lead_id IN (SELECT lead_id FROM sandbox_leads) "
        "AND contract_status = 'none' AND payment_status = 'none'"
    )
    op.execute("DELETE FROM outreach_locks WHERE lead_id IN (SELECT lead_id FROM sandbox_leads)")
    op.execute(
        "UPDATE businesses SET cooldown_until = NULL WHERE id IN "
        "(SELECT business_id FROM leads WHERE id IN (SELECT lead_id FROM sandbox_leads))"
    )
    op.execute("DELETE FROM messages WHERE sandbox")
    op.execute(
        "UPDATE proposals SET approval_status = 'pending', approved_by = NULL, approved_at = NULL "
        "WHERE approval_status = 'approved' AND lead_id IN (SELECT lead_id FROM sandbox_leads)"
    )
    op.execute(
        "UPDATE leads SET status = 'awaiting_approval', status_reason = "
        "'the earlier test send went to the Mailpit sandbox only: approve the real email' "
        "WHERE id IN (SELECT lead_id FROM sandbox_leads)"
    )
    op.execute("DROP TABLE sandbox_leads")
    op.drop_column("messages", "sandbox")


def downgrade() -> None:
    op.add_column(
        "messages",
        sa.Column("sandbox", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.drop_index("ix_leads_trashed_at", table_name="leads")
    op.drop_column("leads", "trashed_from")
    op.drop_column("leads", "trashed_at")
