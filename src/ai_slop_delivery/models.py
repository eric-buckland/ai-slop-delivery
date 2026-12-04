"""Data models for AI Slop Delivery."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class CardStatus(str, Enum):
    AVAILABLE = "available"
    ASSIGNED = "assigned"
    EXHAUSTED = "exhausted"


class SubscriptionStatus(str, Enum):
    STAGED = "STAGED"
    ORDERED = "ORDERED"
    SHIPPED = "SHIPPED"
    CANCELED = "CANCELED"
    WINBACK_READY = "WINBACK_READY"


class VirtualCard(BaseModel):
    """A merchant-locked virtual card stored in the local encrypted vault."""

    id: str
    number: str
    exp: str
    cvv: str
    limit_usd: float = 55.0
    status: CardStatus = CardStatus.AVAILABLE
    assigned_vendor: Optional[str] = None

    def masked_number(self) -> str:
        """Return last-4 masked card number for safe display and logging."""
        digits = "".join(ch for ch in self.number if ch.isdigit())
        last4 = digits[-4:] if len(digits) >= 4 else digits
        return f"****-****-****-{last4}"


class CardVaultData(BaseModel):
    """Root structure of cards_vault.json."""

    cards: list[VirtualCard] = Field(default_factory=list)


class VendorRecord(BaseModel):
    """SQLite ledger row representing a vendor subscription lifecycle."""

    id: Optional[int] = None
    vendor_name: str
    parent_company: str
    email_alias: str
    card_id: Optional[str] = None
    status: SubscriptionStatus = SubscriptionStatus.STAGED
    box_1_total: Optional[float] = None
    cutoff_day: Optional[str] = None
    tracking_number: Optional[str] = None
    carrier: Optional[str] = None
    staged_at: Optional[datetime] = None
    ordered_at: Optional[datetime] = None
    shipped_at: Optional[datetime] = None
    canceled_at: Optional[datetime] = None
    cooldown_until: Optional[datetime] = None
    winback_code: Optional[str] = None
    winback_discount_pct: Optional[int] = None


class DealCandidate(BaseModel):
    """Ranked promo/referral candidate from Module A discovery."""

    brand: str
    promo_code: Optional[str] = None
    promo_url: str
    title: str
    source: str
    discount_pct: Optional[int] = None
    effective_cost_per_meal: Optional[float] = None
    box_size: Optional[int] = None
    shipping_fee: Optional[float] = None
    cutoff_day: Optional[str] = None
    score: float = 0.0
    posted_utc: Optional[datetime] = None


class RotationEntry(BaseModel):
    """One week in the 12-week rotation schedule."""

    week: int
    vendor_name: str
    parent_company: str
    service_type: str
    target_promo: str
    expected_box_1_cost: str
    recommended_card_cap_usd: float = 55.0
    signup_url: str
    account_url: str
    is_local: bool = False
    notes: str = ""
