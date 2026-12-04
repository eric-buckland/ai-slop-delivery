"""12-week meal-prep rotation schedule and vendor metadata."""

from __future__ import annotations

from typing import Optional

from .ledger import SubscriptionLedger
from .models import RotationEntry

ROTATION_SCHEDULE: list[RotationEntry] = [
    RotationEntry(
        week=1,
        vendor_name="Factor",
        parent_company="HelloFresh Group",
        service_type="Ready-to-Eat",
        target_promo="50% off Box 1 + free breakfast item",
        expected_box_1_cost="~$45-$55 for 8 meals",
        recommended_card_cap_usd=55.0,
        signup_url="https://www.factor75.com/plans",
        account_url="https://www.factor75.com/account-settings",
        notes="Cancel immediately after Box 1 tracking email arrives.",
    ),
    RotationEntry(
        week=2,
        vendor_name="CookUnity",
        parent_company="CookUnity",
        service_type="Ready-to-Eat",
        target_promo="50% off Box 1 + free shipping",
        expected_box_1_cost="~$44 for 8 chef meals",
        recommended_card_cap_usd=55.0,
        signup_url="https://www.cookunity.com/",
        account_url="https://www.cookunity.com/account",
        notes="Cancel after Box 1 ships.",
    ),
    RotationEntry(
        week=3,
        vendor_name="EveryPlate",
        parent_company="HelloFresh Group",
        service_type="Meal Kit (Cook)",
        target_promo="$2.99-$3.00/serving or r/mealkits free-box code",
        expected_box_1_cost="~$11-$35 w/ shipping",
        recommended_card_cap_usd=55.0,
        signup_url="https://www.everyplate.com/plans",
        account_url="https://www.everyplate.com/account-settings",
        notes="Space >= 21 days from Factor/Green Chef/HelloFresh.",
    ),
    RotationEntry(
        week=4,
        vendor_name="Thistle",
        parent_company="Thistle",
        service_type="Ready-to-Eat",
        target_promo="50% off Week 1",
        expected_box_1_cost="~$45-$50 plant-forward/protein",
        recommended_card_cap_usd=55.0,
        signup_url="https://www.thistle.co/get-started",
        account_url="https://www.thistle.co/account",
        notes="Cancel after first delivery ships.",
    ),
    RotationEntry(
        week=5,
        vendor_name="Home Chef",
        parent_company="Kroger",
        service_type="Meal Kit / Oven-Ready",
        target_promo="$4.99/serving + free shipping on Box 1",
        expected_box_1_cost="~$30-$40",
        recommended_card_cap_usd=55.0,
        signup_url="https://www.homechef.com/getting-started",
        account_url="https://www.homechef.com/account",
        notes="Watch for 35%+ win-back offers later.",
    ),
    RotationEntry(
        week=6,
        vendor_name="Gobble",
        parent_company="Gobble",
        service_type="15-Min Meal Kit",
        target_promo="6 meals for $36 + free shipping",
        expected_box_1_cost="~$36",
        recommended_card_cap_usd=55.0,
        signup_url="https://www.gobble.com/get-started",
        account_url="https://www.gobble.com/account",
        notes="Single-week deep discount; cancel right after dispatch.",
    ),
    RotationEntry(
        week=7,
        vendor_name="Green Chef",
        parent_company="HelloFresh Group",
        service_type="Organic Meal Kit",
        target_promo="50% off Box 1 + free shipping",
        expected_box_1_cost="~$45-$50",
        recommended_card_cap_usd=55.0,
        signup_url="https://www.greenchef.com/plans",
        account_url="https://www.greenchef.com/account-settings",
        notes="Sister brand to Factor/HelloFresh; use unique +greenchef alias.",
    ),
    RotationEntry(
        week=8,
        vendor_name="Eat Clean",
        parent_company="Eat Clean",
        service_type="Ready-to-Eat",
        target_promo="50% off Box 1",
        expected_box_1_cost="~$41 for 6 meals",
        recommended_card_cap_usd=55.0,
        signup_url="https://www.eatcleanbro.com/",
        account_url="https://www.eatcleanbro.com/account",
        notes="Good keto/paleo/traditional macro option; cancel post-shipment.",
    ),
    RotationEntry(
        week=9,
        vendor_name="HelloFresh",
        parent_company="HelloFresh Group",
        service_type="Meal Kit (Cook)",
        target_promo="10 free meals / Reddit free-box promo",
        expected_box_1_cost="~$11-$35",
        recommended_card_cap_usd=55.0,
        signup_url="https://www.hellofresh.com/plans",
        account_url="https://www.hellofresh.com/account-settings",
        notes="Space >= 21 days after Factor/Green Chef/EveryPlate.",
    ),
    RotationEntry(
        week=10,
        vendor_name="Marley Spoon",
        parent_company="Marley Spoon Group",
        service_type="Gourmet Meal Kit",
        target_promo="40% off Box 1 + free shipping",
        expected_box_1_cost="~$43 for 6 servings",
        recommended_card_cap_usd=55.0,
        signup_url="https://marleyspoon.com/select-plan",
        account_url="https://marleyspoon.com/account",
        notes="Cancel after Box 1 ships.",
    ),
    RotationEntry(
        week=11,
        vendor_name="Local Kitchen",
        parent_company="Local Kitchen",
        service_type="Local Fresh Prep",
        target_promo="15%-25% off first 10+ meal order",
        expected_box_1_cost="~$95-$105",
        recommended_card_cap_usd=105.0,
        signup_url="",
        account_url="",
        is_local=True,
        notes="Optional local kitchen; raise Privacy card cap to ~$105-$120.",
    ),
    RotationEntry(
        week=12,
        vendor_name="Win-Back Cycle",
        parent_company="Dynamic",
        service_type="Ready-to-Eat / Kit",
        target_promo="40%-50% off 'Come Back' email",
        expected_box_1_cost="~$40-$55",
        recommended_card_cap_usd=55.0,
        signup_url="",
        account_url="",
        notes="Selects first WINBACK_READY brand from Weeks 1-4.",
    ),
]


def get_vendor_entry(vendor_name: str) -> Optional[RotationEntry]:
    """Find a rotation entry by case-insensitive vendor name."""
    target = vendor_name.strip().lower()
    for entry in ROTATION_SCHEDULE:
        if entry.vendor_name.lower() == target:
            return entry
    return None


def pick_next_eligible_vendor(
    ledger: SubscriptionLedger,
    parent_spacing_days: int = 21,
) -> Optional[tuple[RotationEntry, str]]:
    """Return the next eligible vendor from the 12-week rotation or WINBACK_READY pool."""
    from .models import SubscriptionStatus

    winbacks = ledger.get_by_status(SubscriptionStatus.WINBACK_READY)
    for wb in winbacks:
        entry = get_vendor_entry(wb.vendor_name)
        if entry is not None:
            return entry, f"Win-back code {wb.winback_code} ({wb.winback_discount_pct}% off)"

    for entry in ROTATION_SCHEDULE:
        if entry.week == 12:
            continue
        ok, reason = ledger.check_eligibility(
            entry.vendor_name,
            entry.parent_company,
            parent_spacing_days=parent_spacing_days,
        )
        if ok:
            return entry, reason

    return None
