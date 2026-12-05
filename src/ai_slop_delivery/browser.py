"""Module C & D: Headed Playwright browser staging and post-shipment cancellation."""

from __future__ import annotations

from typing import Optional

from playwright.sync_api import Page, sync_playwright

from .config import AppConfig
from .ledger import LedgerError, SubscriptionLedger
from .models import RotationEntry, SubscriptionStatus, VirtualCard
from .notify import send_alert
from .rotation import get_vendor_entry
from .vault import CardVault, PasswordVault, VaultError


def _try_fill(page: Page, selectors: list[str], value: str) -> bool:
    """Attempt to fill the first visible matching input on page or child frames."""
    if not value:
        return False
    targets = [page, *page.frames]
    for target in targets:
        for sel in selectors:
            try:
                loc = target.locator(sel).first
                if loc.count() > 0 and loc.is_visible(timeout=400):
                    loc.fill(value)
                    return True
            except Exception:
                continue
    return False


def _has_captcha(page: Page) -> bool:
    """Return True if an interactive CAPTCHA challenge is visible; never bypass."""
    selectors = [
        'iframe[title*="recaptcha challenge" i]',
        'iframe[src*="recaptcha/api2/bframe" i]',
        'iframe[src*="hcaptcha.com/captcha" i]',
        'iframe[src*="challenges.cloudflare.com" i]',
        '#cf-challenge-running',
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=400):
                return True
        except Exception:
            continue
    return False


def _has_place_order_button(page: Page) -> bool:
    """Return True when the final Place Order button is visible."""
    for label in ("Place Order", "Complete Order", "Submit Order", "Pay Now"):
        try:
            btn = page.get_by_role("button", name=label).first
            if btn.count() > 0 and btn.is_visible(timeout=400):
                return True
        except Exception:
            continue
    return False


def _prefill_common_fields(
    page: Page,
    config: AppConfig,
    email_alias: str,
    card: Optional[VirtualCard],
    password: str = "",
) -> None:
    """Best-effort autofill of email, password, shipping address, name, and local virtual card."""
    parts = config.user.full_name.strip().split(None, 1)
    first_name = parts[0] if parts else ""
    last_name = parts[1] if len(parts) > 1 else ""

    _try_fill(
        page,
        ['input[type="email"]', 'input[name*="email" i]', 'input[id*="email" i]'],
        email_alias,
    )
    _try_fill(
        page,
        ['input[type="password"]', 'input[name*="password" i]', 'input[autocomplete="new-password"]'],
        password,
    )
    _try_fill(
        page,
        ['input[name*="first" i]', 'input[autocomplete="given-name"]'],
        first_name,
    )
    _try_fill(
        page,
        ['input[name*="last" i]', 'input[autocomplete="family-name"]'],
        last_name,
    )
    _try_fill(
        page,
        ['input[name="zipcode"]', 'input[name*="zip" i]', 'input[id*="zip" i]', 'input[placeholder*="zip" i]'],
        config.address.zip_code,
    )
    _try_fill(
        page,
        ['input[name*="address1" i]', 'input[name*="street" i]', 'input[id*="street" i]', 'input[autocomplete="street-address"]'],
        config.address.street,
    )
    _try_fill(
        page,
        ['input[name*="address2" i]', 'input[name*="unit" i]', 'input[name*="apt" i]', 'input[autocomplete="address-line2"]'],
        config.address.unit,
    )
    _try_fill(
        page,
        ['input[name*="city" i]', 'input[autocomplete="address-level2"]'],
        config.address.city,
    )
    _try_fill(
        page,
        ['input[name*="state" i]', 'input[autocomplete="address-level1"]'],
        config.address.state,
    )
    _try_fill(
        page,
        ['input[name*="phone" i]', 'input[type="tel"]'],
        config.user.phone,
    )
    # Payment fields (passed directly from local encrypted vault; never logged)
    if card is not None:
        _try_fill(
            page,
            [
                'input[autocomplete="cc-number"]',
                'input[data-elements-stable-field-name="cardNumber"]',
                'input[name*="cardnumber" i]',
                'input[name*="cardNumber" i]',
                'input[placeholder*="card number" i]',
                'input[aria-label*="card number" i]',
            ],
            card.number,
        )
        _try_fill(
            page,
            [
                'input[autocomplete="cc-exp"]',
                'input[data-elements-stable-field-name="cardExpiry"]',
                'input[name*="exp" i]',
                'input[placeholder*="MM" i]',
                'input[aria-label*="expir" i]',
            ],
            card.exp,
        )
        _try_fill(
            page,
            [
                'input[autocomplete="cc-csc"]',
                'input[data-elements-stable-field-name="cardCvc"]',
                'input[name*="cvv" i]',
                'input[name*="cvc" i]',
                'input[name*="security" i]',
                'input[placeholder*="CVC" i]',
                'input[placeholder*="CVV" i]',
            ],
            card.cvv,
        )


def _follow_homepage_promo_if_needed(page: Page) -> None:
    """If on a vendor homepage, follow its active Box 1 promo CTA link to /plans."""
    if "c=" in page.url or "discount_comm_id=" in page.url:
        return
    promo_ctas = (
        'a:has-text("Get 50% Off")',
        'a:has-text("50% Off")',
        'a:has-text("Get Offer")',
        'a[href*="discount_comm_id="]',
        'a[href*="/plans?c="]',
        'a:has-text("GET STARTED")',
    )
    for sel in promo_ctas:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=800):
                href = loc.get_attribute("href")
                if href and ("plan" in href.lower() or "c=" in href.lower() or "discount" in href.lower()):
                    loc.click(timeout=5000)
                    page.wait_for_timeout(2000)
                    return
        except Exception:
            continue


def _advance_checkout_wizard(
    page: Page,
    config: AppConfig,
    email_alias: str,
    card: VirtualCard,
    password: str = "",
) -> None:
    """Step patiently through multi-page signup wizards until CAPTCHA, Place Order, or stuck."""
    next_labels = (
        "Next",
        "Continue",
        "Get Started",
        "Create Account",
        "Register",
        "Save & Continue",
        "Save",
        "Select Meals",
        "Continue to Payment",
        "Proceed to Checkout",
        "Continue to Checkout",
        "Proceed",
    )
    stalled_cycles = 0
    for _ in range(30):
        # Wait patiently through loading spinners / animations up to ~8s per step
        clicked = False
        for _wait in range(16):
            _prefill_common_fields(page, config, email_alias, card, password=password)
            if _has_captcha(page) or _has_place_order_button(page):
                return
            for label in next_labels:
                try:
                    btn = page.get_by_role("button", name=label, exact=True).first
                    if btn.count() > 0 and btn.is_visible(timeout=200) and btn.is_enabled(timeout=200):
                        btn.click(timeout=5000)
                        clicked = True
                        break
                except Exception:
                    continue
            if clicked:
                break
            page.wait_for_timeout(500)

        if clicked:
            stalled_cycles = 0
            page.wait_for_timeout(1500)
        else:
            stalled_cycles += 1
            if stalled_cycles >= 2:
                return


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

    pw_vault = PasswordVault(config.resolve_path("data/passwords.enc"), config.vault)
    vendor_password = pw_vault.get_or_create_password(entry.vendor_name)

    target_url = promo_url or entry.signup_url
    profile_dir = config.resolved_browser_profile
    profile_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=config.browser.headless,
            slow_mo=config.browser.slow_mo_ms,
            args=["--remote-debugging-port=9222"],
        )
        page = context.new_page()
        page.bring_to_front()
        page.goto(target_url, wait_until="domcontentloaded")
        _follow_homepage_promo_if_needed(page)
        _advance_checkout_wizard(page, config, email_alias, card, password=vendor_password)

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


def resume_checkout(
    config: AppConfig,
    ledger: SubscriptionLedger,
    vault: CardVault,
    vendor_name: str,
    cdp_url: str = "http://127.0.0.1:9222",
) -> None:
    """Attach to an already-open Chrome session via CDP and continue from current page."""
    entry = get_vendor_entry(vendor_name)
    if entry is None:
        raise ValueError(f"Unknown vendor '{vendor_name}'.")
    latest = ledger.get_latest_for_vendor(entry.vendor_name)
    if latest is None or not latest.card_id:
        raise LedgerError(f"No staged record with assigned card for '{entry.vendor_name}'.")
    card = vault.get_card(latest.card_id)
    if card is None:
        raise VaultError(f"Card '{latest.card_id}' not found in vault.")
    pw_vault = PasswordVault(config.resolve_path("data/passwords.enc"), config.vault)
    vendor_password = pw_vault.get_or_create_password(entry.vendor_name)

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        context = browser.contexts[0]
        page = context.pages[-1]
        page.bring_to_front()
        _advance_checkout_wizard(page, config, latest.email_alias, card, password=vendor_password)
        send_alert(
            f"Resumed Checkout: {entry.vendor_name}",
            f"Continued from {page.url} with card {card.id} ({card.masked_number()}).",
            config.notifications,
        )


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
        page.bring_to_front()
        page.goto(entry.account_url, wait_until="domcontentloaded")
        pw_vault = PasswordVault(config.resolve_path("data/passwords.enc"), config.vault)
        latest = ledger.get_latest_for_vendor(entry.vendor_name)
        alias = latest.email_alias if latest else config.email_alias_for(entry.vendor_name)
        _prefill_common_fields(
            page, config, alias, card=None, password=pw_vault.get_or_create_password(entry.vendor_name)
        )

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
