"""MIME building for outgoing email and the local syntax + MX verifier."""

from __future__ import annotations

import re
from email.message import EmailMessage
from email.utils import formatdate
from typing import Any, ClassVar

import dns.asyncresolver
import dns.exception
import dns.resolver
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.email import OutgoingEmail
from app.adapters.verification import VerificationResult
from app.db.models import VerificationStatus


def build_mime(email: OutgoingEmail, message_id: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = email.from_address
    msg["To"] = email.to
    msg["Subject"] = email.subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = message_id
    if email.reply_to:
        msg["Reply-To"] = email.reply_to
    for k, v in email.headers.items():
        if k.lower() not in {"from", "to", "subject", "date", "message-id", "reply-to"}:
            msg[k] = v
    for k, v in email.tags.items():
        msg[f"X-Tag-{re.sub(r'[^A-Za-z0-9-]', '-', k)}"] = v
    msg.set_content(email.text)
    msg.add_alternative(email.html, subtype="html")
    for a in email.attachments:
        maintype, _, subtype = a.content_type.partition("/")
        msg.add_attachment(
            a.content,
            maintype=maintype or "application",
            subtype=subtype or "octet-stream",
            filename=a.filename,
        )
    return msg


# ── local verifier ───────────────────────────────────────────────────────────

_EMAIL = re.compile(
    r"^(?=.{3,254}$)[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$"
)


class LocalVerifier:
    """Free verification: RFC-ish syntax + the domain must accept mail (MX record, not a
    null MX). It cannot see whether the mailbox itself exists — shown as 'syntax + MX'."""

    name: ClassVar[str] = "local_verifier"
    is_mock: ClassVar[bool] = False

    def __init__(self, resolver: Any | None = None) -> None:
        self._resolver = resolver

    async def _mx(self, domain: str) -> list[tuple[int, str]]:
        resolver = self._resolver or dns.asyncresolver.Resolver()
        answer = await resolver.resolve(domain, "MX", lifetime=8)
        return [(int(r.preference), str(r.exchange).rstrip(".")) for r in answer]

    async def verify(self, session: AsyncSession, email: str, *, agent: str) -> VerificationResult:
        addr = email.strip()
        if not _EMAIL.match(addr) or ".." in addr:
            return VerificationResult(
                email=email, status=VerificationStatus.INVALID, provider_status="bad_syntax"
            )
        domain = addr.rsplit("@", 1)[1].lower()
        try:
            mx = await self._mx(domain)
        except dns.resolver.NXDOMAIN:
            return VerificationResult(
                email=email, status=VerificationStatus.INVALID, provider_status="no_domain"
            )
        except dns.resolver.NoAnswer:
            return VerificationResult(
                email=email, status=VerificationStatus.UNKNOWN, provider_status="no_mx"
            )
        except (dns.exception.DNSException, OSError) as exc:
            return VerificationResult(
                email=email,
                status=VerificationStatus.UNKNOWN,
                provider_status="dns_error",
                sub_status=type(exc).__name__,
            )
        if not mx or all(host in ("", ".") for _, host in mx):
            return VerificationResult(
                email=email, status=VerificationStatus.INVALID, provider_status="null_mx"
            )
        return VerificationResult(
            email=email,
            status=VerificationStatus.VALID,
            provider_status="syntax_mx_ok",
            sub_status=sorted(mx)[0][1],
        )
