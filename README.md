# AI Slop Delivery

Local, human-in-the-loop meal-prep subscription rotation system.

## Architecture

1. **Encrypted Card Pool (`cards_vault.json`)**: Stores Privacy.com Merchant-Locked virtual cards locally (encrypted via `age`, `gpg`, or Windows DPAPI). Triggers a low-stock alert when `available <= 1`.
2. **SQLite Vendor Ledger (`subscriptions.db`)**: Tracks every subscription through `STAGED -> ORDERED -> SHIPPED -> CANCELED -> WINBACK_READY`, enforcing 90-day brand cooldowns and 3–4 week parent-company spacing (e.g., HelloFresh Group: Factor, Green Chef, EveryPlate, HelloFresh; Marley Spoon Group: Marley Spoon, Dinnerly).
3. **Deal Discovery (Module A)**: Read-only Reddit JSON scraper (`r/mealkits`, `r/ReadyMeals`, `r/Frugal`) that ranks active promo/referral candidates against your eligible rotation.
4. **Browser Staging (Module C)**: Headed Playwright with a persistent local profile. Fills address, `+alias` email, and virtual card details from the local vault, applies dietary filters, and **pauses at final checkout** for human CAPTCHA solving and `Place Order`.
5. **Lifecycle Watchdog (Module D)**: Monitors your inbox via IMAP (`you+brand@gmail.com`) for carrier tracking (FedEx, UPS, OnTrac), triggers post-shipment cancellation, verifies the cancellation confirmation email, and scans for 40%+ win-back promos.

## Quick Start

```powershell
cd C:\Users\Eric\ai-slop-delivery
pip install -e .
playwright install chromium
aislop init
```

## CLI Commands

- `aislop init` — Initialize data directory, `config.toml`, `subscriptions.db`, and empty encrypted vault.
- `aislop status` — Show current rotation week, active subscriptions, cooldowns, and vault card count.
- `aislop vault add` — Add a Privacy.com virtual card to the encrypted vault.
- `aislop vault list` — List vault cards (masked numbers).
- `aislop discover` — Scrape Reddit deal threads and rank eligible brands.
- `aislop stage <vendor>` — Open headed browser to stage cart & checkout (pauses for human approval).
- `aislop mark-ordered <vendor> --total 45.00` — Record an order after clicking Place Order.
- `aislop watch` — Poll IMAP inbox for shipping tracking, cancellation confirmations, and win-back offers.
- `aislop cancel <vendor>` — Run cancellation workflow (refuses unless status is `SHIPPED`).
- `aislop schedule` — Print/install the Sunday morning Windows Task Scheduler job.

## Testing

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```
