"""Module D: Inbox watchdog for tracking, cancellation confirmation, and win-back emails."""

from __future__ import annotations

import email
import imaplib
import os
import re
from dataclasses import dataclass
from email.message import Message
from typing import Optional

from .config import AppConfig
from .ledger import SubscriptionLedger
from .models import SubscriptionStatus

CARRIER_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("FedEx", re.compile(r"\bfedex\b.*?\b(\d{12,20})\b", re.IGNORECASE | re.DOTALL)),
    ("UPS", re.compile(r"\b(1Z[0-9A-Z]{16})\b", re.IGNORECASE)),
    ("OnTrac", re.compile(r"\bontrac\b.*?\b([CD]\d{14})\b", re.IGNORECASE | re.DOTALL)),
    ("USPS", re.compile(r"\busps\b.*?\b(9[2345]\d{18,24})\b", re.IGNORECASE | re.DOTALL)),
]

SHIPPED_HINT_RE = re.compile(
    r"\b(has shipped|is on the way|out for delivery|tracking number|carrier tracking)\b",
    re.IGNORECASE,
)

CANCEL_CONFIRM_RE = re.compile(
    r"(subscription\s+has\s+been\s+cancell?ed|membership\s+(?:is|has\s+been)\s+cancell?ed|"
    r"plan\s+has\s+been\s+cancell?ed|cancell?ation\s+confirm(?:ed|ation))",
    re.IGNORECASE,
)

WINBACK_HINT_RE = re.compile(
    r"(come\s+back|we\s+miss\s+you|reactivate|return\s+offer|special\s+offer)",
    re.IGNORECASE,
)
DISCOUNT_PCT_RE = re.compile(r"(\d{2})\s*%\s*off", re.IGNORECASE)
WINBACK_CODE_RE = re.compile(
    r"\b(?:promo\s+code|coupon\s+code|code|promo)\s*[:\-]?\s+(?!(?:code|promo|for|with|off)\b)([A-Z0-9]{4,16})\b",
    re.IGNORECASE,
)


@dataclass
class EmailEvent:
    kind: str  # "SHIPPED", "CANCELED", "WINBACK", "OTHER"
    vendor_name: str
    carrier: Optional[str] = None
    tracking_number: Optional[str] = None
    winback_code: Optional[str] = None
    discount_pct: Optional[int] = None
    subject: str = ""


def _extract_body_text(msg: Message) -> str:
    parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/plain", "text/html"):
                payload = part.get_payload(decode=True)
                if payload:
                    parts.append(payload.decode(part.get_content_charset() or "utf-8", errors="replace"))
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            parts.append(payload.decode(msg.get_content_charset() or "utf-8", errors="replace"))
    text = "\n".join(parts)
    return re.sub(r"<[^>]+>", " ", text)


def match_vendor_from_recipient(to_header: str, known_aliases: dict[str, str]) -> Optional[str]:
    """Match an email's To/Delivered-To header against known `you+brand@gmail.com` aliases."""
    low = to_header.lower()
    for alias, vendor in known_aliases.items():
        if alias.lower() in low:
            return vendor
    return None


def classify_email(
    subject: str,
    body: str,
    vendor_name: str,
    min_winback_pct: int = 40,
) -> EmailEvent:
    """Classify an email for a known vendor into SHIPPED, CANCELED, WINBACK, or OTHER."""
    combined = f"{subject}\n{body}"

    if CANCEL_CONFIRM_RE.search(combined):
        return EmailEvent(kind="CANCELED", vendor_name=vendor_name, subject=subject)

    for carrier, pattern in CARRIER_PATTERNS:
        m = pattern.search(combined)
        if m:
            return EmailEvent(
                kind="SHIPPED",
                vendor_name=vendor_name,
                carrier=carrier,
                tracking_number=m.group(1),
                subject=subject,
            )

    if SHIPPED_HINT_RE.search(combined):
        return EmailEvent(
            kind="SHIPPED",
            vendor_name=vendor_name,
            carrier="Unknown",
            tracking_number="DETECTED_IN_EMAIL",
            subject=subject,
        )

    pct_match = DISCOUNT_PCT_RE.search(combined)
    if pct_match and int(pct_match.group(1)) >= min_winback_pct and WINBACK_HINT_RE.search(combined):
        code_match = WINBACK_CODE_RE.search(combined)
        return EmailEvent(
            kind="WINBACK",
            vendor_name=vendor_name,
            winback_code=code_match.group(1).upper() if code_match else "EMAIL_LINK",
            discount_pct=int(pct_match.group(1)),
            subject=subject,
        )

    return EmailEvent(kind="OTHER", vendor_name=vendor_name, subject=subject)


def poll_inbox(config: AppConfig, ledger: SubscriptionLedger, lookback_limit: int = 50) -> list[EmailEvent]:
    """Connect to IMAP, inspect recent emails for tracked +alias addresses, and update ledger."""
    password = config.imap.password or os.environ.get(config.imap.password_env, "")
    if not config.imap.username or not password:
        raise RuntimeError(
            f"IMAP credentials missing: set imap.username and password in `aislop ui` "
            f"(or env var {config.imap.password_env})."
        )

    records = ledger.list_all()
    alias_to_vendor = {r.email_alias: r.vendor_name for r in records}
    if not alias_to_vendor:
        return []

    events: list[EmailEvent] = []
    with imaplib.IMAP4_SSL(config.imap.host, config.imap.port) as mail:
        mail.login(config.imap.username, password)
        mail.select(config.imap.mailbox, readonly=True)
        _, data = mail.search(None, "ALL")
        msg_ids = data[0].split() if data and data[0] else []
        for msg_id in msg_ids[-lookback_limit:]:
            _, msg_data = mail.fetch(msg_id, "(RFC822)")
            if not msg_data or not isinstance(msg_data[0], tuple):
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            recipient_hdr = " ".join(
                str(msg.get(h, "")) for h in ("To", "Delivered-To", "X-Original-To")
            )
            vendor = match_vendor_from_recipient(recipient_hdr, alias_to_vendor)
            if not vendor:
                continue

            subject = str(msg.get("Subject", ""))
            body = _extract_body_text(msg)
            ev = classify_email(
                subject,
                body,
                vendor,
                min_winback_pct=config.guardrails.winback_min_discount_pct,
            )
            if ev.kind == "OTHER":
                continue

            latest = ledger.get_latest_for_vendor(vendor)
            if ev.kind == "SHIPPED" and latest and latest.status == SubscriptionStatus.ORDERED:
                ledger.mark_shipped(
                    vendor,
                    carrier=ev.carrier or "Unknown",
                    tracking_number=ev.tracking_number or "DETECTED",
                    cooldown_days=config.guardrails.cooldown_days,
                )
                events.append(ev)
            elif ev.kind == "CANCELED" and latest and latest.status == SubscriptionStatus.SHIPPED:
                ledger.mark_canceled(vendor)
                events.append(ev)
            elif ev.kind == "WINBACK" and latest and latest.status == SubscriptionStatus.CANCELED:
                ledger.mark_winback_ready(
                    vendor,
                    winback_code=ev.winback_code or "EMAIL_LINK",
                    discount_pct=ev.discount_pct or config.guardrails.winback_min_discount_pct,
                )
                events.append(ev)

    return events
