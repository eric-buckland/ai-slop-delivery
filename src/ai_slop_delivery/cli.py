"""Typer + Rich CLI for AI Slop Delivery."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from .browser import open_cancellation_flow, resume_checkout, stage_checkout
from .config import AppConfig, load_config, save_encrypted_config
from .deals import fetch_reddit_deals, rank_eligible_deals
from .ledger import LedgerError, SubscriptionLedger
from .models import CardVaultData, SubscriptionStatus, VirtualCard
from .notify import send_alert
from .rotation import ROTATION_SCHEDULE, pick_next_eligible_vendor
from .ui import run_ui
from .vault import CardVault, VaultError
from .watchdog import poll_inbox

app = typer.Typer(help="AI Slop Delivery — human-in-the-loop meal-prep rotation CLI.")
vault_app = typer.Typer(help="Manage encrypted virtual card pool.")
app.add_typer(vault_app, name="vault")

console = Console()


def _ctx(config_path: Optional[Path] = None) -> tuple[AppConfig, SubscriptionLedger, CardVault]:
    cfg = load_config(config_path)
    ledger = SubscriptionLedger(cfg.resolved_db_path)
    vault = CardVault(cfg.resolved_vault_path, cfg.vault)
    return cfg, ledger, vault


@app.command()
def init(
    config_path: Path = typer.Option(Path("config.toml"), help="Root config anchor path"),
) -> None:
    """Initialize encrypted config (data/config.enc), SQLite ledger, and encrypted card vault."""
    cfg, ledger, vault = _ctx(config_path)
    enc_path = save_encrypted_config(cfg, config_path=config_path)
    console.print(f"[green]Initialized encrypted config at {enc_path}[/green]")
    if not cfg.resolved_vault_path.exists():
        vault.save(CardVaultData())
        console.print(f"[green]Initialized encrypted vault at {cfg.resolved_vault_path}[/green]")
    console.print(f"[green]SQLite ledger ready at {ledger.db_path}[/green]")


@app.command()
def status() -> None:
    """Show active subscriptions, next eligible brand, and vault stock."""
    cfg, ledger, vault = _ctx()
    avail = len(vault.available_cards())
    low_flag = " [bold red](LOW STOCK!)[/bold red]" if vault.is_low_stock(cfg.guardrails.low_stock_card_threshold) else ""
    console.print(f"Available virtual cards: [bold]{avail}[/bold]{low_flag}")

    nxt = pick_next_eligible_vendor(ledger, cfg.guardrails.parent_spacing_days)
    if nxt:
        entry, reason = nxt
        console.print(
            f"Next eligible brand: [bold cyan]Week {entry.week}: {entry.vendor_name}[/bold cyan] "
            f"({entry.target_promo}) — {reason}"
        )
    else:
        console.print("[yellow]No eligible brand right now (all in cooldown or parent spacing).[/yellow]")

    records = ledger.list_all()
    if not records:
        console.print("[dim]No subscriptions recorded yet.[/dim]")
        return

    table = Table(title="Subscription Ledger")
    table.add_column("Vendor")
    table.add_column("Parent")
    table.add_column("Alias")
    table.add_column("Card")
    table.add_column("Status")
    table.add_column("Total")
    table.add_column("Cooldown Until")
    for r in records:
        table.add_row(
            r.vendor_name,
            r.parent_company,
            r.email_alias,
            r.card_id or "-",
            r.status.value,
            f"${r.box_1_total:.2f}" if r.box_1_total is not None else "-",
            r.cooldown_until.strftime("%Y-%m-%d") if r.cooldown_until else "-",
        )
    console.print(table)


@app.command()
def rotation() -> None:
    """Display the 12-week rotation schedule."""
    table = Table(title="12-Week Rotation Schedule")
    table.add_column("Wk", justify="right")
    table.add_column("Service")
    table.add_column("Parent")
    table.add_column("Type")
    table.add_column("Target Promo")
    table.add_column("Cap")
    for e in ROTATION_SCHEDULE:
        table.add_row(
            str(e.week),
            e.vendor_name,
            e.parent_company,
            e.service_type,
            e.target_promo,
            f"${e.recommended_card_cap_usd:.0f}",
        )
    console.print(table)


@vault_app.command("add")
def vault_add(
    card_id: str = typer.Option(..., prompt=True, help="Short ID e.g. priv_01"),
    number: str = typer.Option(..., prompt=True, hide_input=True, help="16-digit card number"),
    exp: str = typer.Option(..., prompt=True, help="MM/YY"),
    cvv: str = typer.Option(..., prompt=True, hide_input=True, help="3-4 digit CVV"),
    limit_usd: float = typer.Option(55.0, prompt=True, help="Spend cap in USD"),
) -> None:
    """Add a Privacy.com Merchant-Locked virtual card to the encrypted vault."""
    _, _, vault = _ctx()
    card = VirtualCard(id=card_id, number=number, exp=exp, cvv=cvv, limit_usd=limit_usd)
    try:
        vault.add_card(card)
        console.print(f"[green]Added {card.id} ({card.masked_number()}, cap ${card.limit_usd:.2f})[/green]")
    except VaultError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)


@vault_app.command("list")
def vault_list() -> None:
    """List virtual cards in the vault (card numbers masked)."""
    _, _, vault = _ctx()
    data = vault.load()
    table = Table(title="Encrypted Virtual Card Pool")
    table.add_column("ID")
    table.add_column("Number")
    table.add_column("Exp")
    table.add_column("Cap")
    table.add_column("Status")
    table.add_column("Vendor")
    for c in data.cards:
        table.add_row(
            c.id,
            c.masked_number(),
            c.exp,
            f"${c.limit_usd:.2f}",
            c.status.value,
            c.assigned_vendor or "-",
        )
    console.print(table)


@app.command()
def discover(limit: int = typer.Option(25, help="Posts per subreddit to inspect")) -> None:
    """Scrape Reddit deal threads (read-only) and rank eligible brands."""
    cfg, ledger, _ = _ctx()
    candidates = fetch_reddit_deals(limit=limit)
    ranked = rank_eligible_deals(candidates, ledger, cfg.guardrails.parent_spacing_days)
    table = Table(title="Ranked Meal-Prep Deals")
    table.add_column("Eligible")
    table.add_column("Brand")
    table.add_column("Source")
    table.add_column("Score", justify="right")
    table.add_column("Title / Reason")
    for cand, ok, reason in ranked[:15]:
        elig_str = "[green]YES[/green]" if ok else f"[red]NO[/red] ({reason})"
        table.add_row(elig_str, cand.brand, cand.source, f"{cand.score:.1f}", cand.title[:65])
    console.print(table)


@app.command()
def stage(
    vendor: Optional[str] = typer.Argument(None, help="Vendor name (defaults to next eligible in rotation)"),
    promo_url: Optional[str] = typer.Option(None, help="Override signup URL with a Reddit promo link"),
) -> None:
    """Open headed browser to stage checkout and pause for Human Approval Gate."""
    cfg, ledger, vault = _ctx()
    if vendor is None:
        nxt = pick_next_eligible_vendor(ledger, cfg.guardrails.parent_spacing_days)
        if not nxt:
            console.print("[red]No eligible vendor available right now.[/red]")
            raise typer.Exit(1)
        vendor = nxt[0].vendor_name
        console.print(f"[cyan]Selected next eligible vendor: {vendor} ({nxt[1]})[/cyan]")

    try:
        stage_checkout(cfg, ledger, vault, vendor, promo_url=promo_url)
    except (LedgerError, VaultError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)


@app.command()
def resume(
    vendor: str = typer.Argument(..., help="Vendor name to resume on already-open Chrome"),
    cdp_url: str = typer.Option("http://127.0.0.1:9222", help="Chrome remote debugging URL"),
) -> None:
    """Attach to an already-open Chrome session and continue filling/advancing."""
    cfg, ledger, vault = _ctx()
    try:
        resume_checkout(cfg, ledger, vault, vendor, cdp_url=cdp_url)
    except Exception as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)


@app.command("mark-ordered")
def mark_ordered(
    vendor: str = typer.Argument(..., help="Vendor name"),
    total: float = typer.Option(..., help="Box 1 total paid in USD"),
) -> None:
    """Record Box 1 as ORDERED after clicking Place Order."""
    _, ledger, _ = _ctx()
    try:
        rec = ledger.mark_ordered(vendor, box_1_total=total)
        console.print(f"[green]{rec.vendor_name} marked ORDERED (${total:.2f}).[/green]")
    except LedgerError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)


@app.command("mark-shipped")
def mark_shipped(
    vendor: str = typer.Argument(..., help="Vendor name"),
    carrier: str = typer.Option("FedEx", help="Carrier name"),
    tracking: str = typer.Option("MANUAL", help="Tracking number"),
) -> None:
    """Manually mark an order SHIPPED (normally automated by `aislop watch`)."""
    cfg, ledger, _ = _ctx()
    try:
        rec = ledger.mark_shipped(
            vendor, carrier=carrier, tracking_number=tracking, cooldown_days=cfg.guardrails.cooldown_days
        )
        console.print(f"[green]{rec.vendor_name} marked SHIPPED ({carrier} {tracking}). Ready to cancel.[/green]")
    except LedgerError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)


@app.command()
def watch(lookback: int = typer.Option(50, help="Recent emails to inspect")) -> None:
    """Poll IMAP inbox for tracking, cancellation confirmations, and 40%+ win-backs."""
    cfg, ledger, vault = _ctx()
    events = poll_inbox(cfg, ledger, lookback_limit=lookback)
    if not events:
        console.print("[dim]No new shipping, cancellation, or win-back events detected.[/dim]")
        return

    for ev in events:
        if ev.kind == "SHIPPED":
            send_alert(
                f"Box 1 Shipped: {ev.vendor_name}",
                f"Carrier: {ev.carrier} ({ev.tracking_number}). Run `aislop cancel \"{ev.vendor_name}\"` now.",
                cfg.notifications,
            )
        elif ev.kind == "CANCELED":
            rec = ledger.get_latest_for_vendor(ev.vendor_name)
            if rec and rec.card_id:
                try:
                    vault.mark_exhausted(rec.card_id)
                except VaultError:
                    pass
            send_alert(
                f"Cancellation Confirmed: {ev.vendor_name}",
                f"Confirmation email verified. 90-day cooldown active.",
                cfg.notifications,
            )
        elif ev.kind == "WINBACK":
            send_alert(
                f"Win-Back Offer: {ev.vendor_name}",
                f"{ev.discount_pct}% off detected (code: {ev.winback_code}).",
                cfg.notifications,
            )


@app.command()
def cancel(vendor: str = typer.Argument(..., help="Vendor name")) -> None:
    """Open account settings to cancel a SHIPPED subscription (blocks pre-shipment cancels)."""
    cfg, ledger, _ = _ctx()
    try:
        open_cancellation_flow(cfg, ledger, vendor)
    except (LedgerError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)


@app.command("mark-canceled")
def mark_canceled_cmd(vendor: str = typer.Argument(..., help="Vendor name")) -> None:
    """Manually mark a SHIPPED subscription CANCELED after confirming email receipt."""
    _, ledger, vault = _ctx()
    try:
        rec = ledger.mark_canceled(vendor)
        if rec.card_id:
            try:
                vault.mark_exhausted(rec.card_id)
            except VaultError:
                pass
        console.print(f"[green]{rec.vendor_name} marked CANCELED. Cooldown until {rec.cooldown_until:%Y-%m-%d}.[/green]")
    except LedgerError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)


@app.command()
def ui(
    port: int = typer.Option(8780, help="Localhost port for the setup web UI"),
    no_browser: bool = typer.Option(False, "--no-browser", help="Do not auto-open browser"),
    config_path: Path = typer.Option(Path("config.toml"), help="Path to config.toml"),
) -> None:
    """Launch a local web interface to enter settings and virtual cards."""
    run_ui(config_path=config_path, port=port, open_browser=not no_browser)


if __name__ == "__main__":
    app()
