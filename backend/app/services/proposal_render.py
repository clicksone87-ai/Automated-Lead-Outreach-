"""Turns a proposal's stored parts (greeting, intro, findings, closing, sign-off) into the email
body with today's sender identity and links.

The body is rendered once when the proposal is written, but the sender details can change
before it goes out (an approved email held while they were placeholders), and a quick tunnel's
preview address changes on every restart. Rendering again just before delivery keeps the
approved wording and refreshes only the footer, the sign-off name and the links.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.email_render import Rendered
from app.adapters.registry import Adapters
from app.config import Settings
from app.db.models import Lead, Proposal
from app.services import attachments as attachment_policy
from app.services.email_links import preview_id_for, preview_public_url, sender_props
from app.services.offer import offer_props
from app.services.tunnel import preview_base
from app.services.unsubscribe import make_token, unsubscribe_link

#: Parts a proposal needs before it can be rendered again (older rows may lack them).
_PARTS = ("greeting", "intro", "closing", "signoff")


async def render_proposal(
    session: AsyncSession,
    settings: Settings,
    adapters: Adapters,
    proposal: Proposal,
    lead: Lead,
    *,
    draft: dict[str, Any],
    subject: str,
) -> tuple[dict[str, Any], Rendered]:
    """Render `draft` for `proposal`; returns the draft with rebuilt links and the email body.
    Links are rebuilt from settings so an older draft can never carry a localhost address."""
    draft = dict(draft)
    token = make_token(settings, lead.business_id, proposal.to_email or f"lead:{lead.id}")
    draft["unsubscribe_url"] = unsubscribe_link(settings, token)
    if draft.get("preview_url"):
        tunnel = await preview_base(settings, session)
        draft["preview_url"] = preview_public_url(
            settings, preview_id_for(lead.id), tunnel.base_url
        )
    else:
        draft["preview_url"] = None
    assert adapters.renderer is not None
    rendered = await adapters.renderer.render(
        "proposal",
        {
            "language": proposal.language, "subject": subject,
            "previewText": draft.get("preview_text", subject),
            "greeting": draft.get("greeting", ""), "intro": draft.get("intro", ""),
            "findings": [c["text"] for c in proposal.claims], "closing": draft.get("closing", ""),
            "signoff": draft.get("signoff", ""),
            "sender": sender_props(settings),
            "unsubscribeUrl": draft["unsubscribe_url"], "previewUrl": draft["preview_url"],
            "attachments": attachment_policy.template_flags(proposal.attachments),
            "offer": offer_props(settings, proposal.language),
        },
    )  # fmt: skip
    return draft, rendered


async def refresh_body(
    session: AsyncSession, settings: Settings, adapters: Adapters, proposal: Proposal, lead: Lead
) -> bool:
    """Re-render an approved proposal with the current sender identity and links just before it
    is delivered. Returns False (stored body kept) when the stored parts are incomplete."""
    stored = proposal.draft or {}
    if adapters.renderer is None or not all(k in stored for k in _PARTS):
        return False
    draft, rendered = await render_proposal(
        session, settings, adapters, proposal, lead, draft=stored, subject=proposal.subject
    )
    proposal.draft, proposal.body_html, proposal.body_text = draft, rendered.html, rendered.text
    return True
