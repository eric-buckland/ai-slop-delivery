"""Module C & D: Headed Playwright browser staging and post-shipment cancellation."""

from __future__ import annotations

from typing import Optional

from playwright.sync_api import Page, sync_playwright

from .config import AppConfig
from .ledger import LedgerError, SubscriptionLedger
from .models import RotationEntry, SubscriptionStatus, VirtualCard
from .notify import send_alert
from .rotation import get_vendor_entry
from .vault import CardVault, VaultError


def _try_fill(page: Page, selectors: list[str], value: str) -> bool:
    """Attempt to fill the first visible matching input; return True if filled."""
    if not value:
        return False
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=800):
                loc.fill(value)
                return True
        except Exception:
            continue
    return False


def _prefill_common_fields(page: Page, config: AppConfig, email_alias: str, card: VirtualCard) -> None:
    """Best-effort autofill of email, shipping address, and local virtual card."""
    _try_fill(
        page,
        ['input[type="email"]', 'input[name*="email" i]', 'input[id*="email" i]'],
        email_alias,
    )
    _try_fill(
        page,
        ['input[name*="zip" i]', 'input[id*="zip" i]', 'input[placeholder*="zip" i]'],
        config.address.zip_code,
    )
    _try_fill(
        page,
        ['input[name*="address" i]', 'input[id*="street" i]', 'input[autocomplete="street-address"]'],
        config.address.street,
    )
    _try_fill(
        page,
        ['input[name*="city" i]', 'input[autocomplete="address-level2"]'],
        config.address.city,
    )
    _try_fill(
        page,
        ['input[name*="phone" i]', 'input[type="tel"]'],
        config.user.phone,
    )
    # Payment fields (passed directly from local encrypted vault; never logged)
    _try_fill(
        page,
        ['input[autocomplete="cc-number"]', 'input[name*="cardnumber" i]'],
        card.number,
    )
    _try_fill(
        page,
        ['input[autocomplete="cc-exp"]', 'input[name*="exp" i]'],
        card.exp,
    )
    _try_fill(
        page,
        ['input[autocomplete="cc-csc"]', 'input[name*="cvv" i]', 'input[name*="cvc" i]'],
        card.cvv,
    )


def stage_checkout(
    config: AppConfig,
    ledger: SubscriptionLedger,
    vault: CardVault,
    vendor_name: str,
    promo_url: Optional[str] = None,
) -> None:
    """Open headed browser to stage a vendor checkout and pause for human approval."""
    entry: Optional[RotationEntry] = get_vendor_entry(vendor_name)
    if entry is None:
        raise ValueError(f"Unknown vendor '{vendor_name}'. Check `aislop rotation` for supported names.")

    latest = ledger.get_latest_for_vendor(entry.vendor_name)
    if latest is not None and latest.status == SubscriptionStatus.STAGED and latest.card_id:
        card = vault.get_card(latest.card_id)
        if card is None:
            raise VaultError(f"Assigned card '{latest.card_id}' not found in vault.")
        email_alias = latest.email_alias
    else:
        ok, reason = ledger.check_eligibility(
            entry.vendor_name,
            entry.parent_company,
            parent_spacing_days=config.guardrails.parent_spacing_days,
        )
        if not ok:
            raise LedgerError(reason)

        required_cap = entry.recommended_card_cap_usd
        card = vault.allocate_card(entry.vendor_name, required_limit_usd=required_cap)
        email_alias = config.email_alias_for(entry.vendor_name)

        if vault.is_low_stock(threshold=config.guardrails.low_stock_card_threshold):
            remaining = len(vault.available_cards())
            send_alert(
                "Low Virtual Card Stock",
                f"Only {remaining} available virtual card(s) left in vault. "
                "Log into Privacy.com and mint 4 more Merchant-Locked cards ($55 cap).",
                config.notifications,
                urgent=True,
            )

        ledger.record_staged(
            vendor_name=entry.vendor_name,
            parent_company=entry.parent_company,
            email_alias=email_alias,
            card_id=card.id,
        )

    target_url = promo_url or entry.signup_url
    profile_dir = config.resolved_browser_profile
    profile_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=config.browser.headless,
            slow_mo=config.browser.slow_mo_ms,
        )
        page = context.new_page()
        page.bring_to_front()
        page.goto(target_url, wait_until="domcontentloaded")
        _prefill_common_fields(page, config, email_alias, card)

        if config.dietary.optimization_mode == "lowest_price_per_meal":
            goal_line = (
                f"Pricing goal: Optimum $/meal (<= ${config.dietary.max_cost_per_meal_usd:.2f}/meal; "
                f"pick box size maximizing promo discount within ${card.limit_usd:.2f} cap)"
            )
        else:
            prot = f">= {config.dietary.min_protein_g}g protein" if config.dietary.min_protein_g else "any protein"
            meals = f"{config.dietary.default_meals} meals" if config.dietary.default_meals else "flexible box size"
            goal_line = f"Dietary target: {prot}, {meals}"

        send_alert(
            f"Human Approval Gate: {entry.vendor_name}",
            (
                f"Browser staged at: {target_url}\n"
                f"Email alias: {email_alias}\n"
                f"Virtual card: {card.id} ({card.masked_number()}, cap ${card.limit_usd:.2f})\n"
                f"{goal_line}; exclude {', '.join(config.dietary.excluded_ingredients)}.\n\n"
                "Review meals, solve any CAPTCHA, verify the promo discount, "
                "click Place Order, then press Enter in this terminal."
            ),
            config.notifications,
        )
        input("Press Enter after you have clicked Place Order (or Ctrl+C to abort)... ")
        context.close()


def open_cancellation_flow(
    config: AppConfig,
    ledger: SubscriptionLedger,
    vendor_name: str,
) -> None:
    """Open headed browser to account settings for post-shipment cancellation."""
    ok, reason = ledger.can_cancel(vendor_name)
    if not ok:
        raise LedgerError(reason)

    entry = get_vendor_entry(vendor_name)
    if entry is None or not entry.account_url:
        raise ValueError(f"No account URL configured for '{vendor_name}'.")

    profile_dir = config.resolved_browser_profile
    profile_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=config.browser.headless,
            slow_mo=config.browser.slow_mo_ms,
        )
        page = context.new_page()
        page.goto(entry.account_url, wait_until="domcontentloaded")

        send_alert(
            f"Cancellation Flow Open: {entry.vendor_name}",
            (
                f"Navigated to {entry.account_url}.\n"
                "Step through the retention modal ('Too expensive' / 'No longer needed').\n"
                "Note: Ledger marks CANCELED only after `aislop watch` verifies the "
                "cancellation confirmation email."
            ),
            config.notifications,
        )
        input("Press Enter once cancellation is submitted in the browser... ")
        context.close()
