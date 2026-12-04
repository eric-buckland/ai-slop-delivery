"""Notification helpers (Console, Windows desktop toast, Slack, Telegram)."""

from __future__ import annotations

import subprocess
import sys

import httpx
from rich.console import Console
from rich.panel import Panel

from .config import NotificationsConfig

console = Console()


def send_alert(
    title: str,
    message: str,
    config: NotificationsConfig,
    urgent: bool = False,
) -> None:
    """Dispatch an alert to console and any configured notification channels."""
    style = "bold red" if urgent else "bold cyan"
    console.print(Panel(message, title=title, border_style=style))

    if config.desktop_alert and sys.platform == "win32":
        _send_windows_toast(title, message)

    if config.slack_webhook_url:
        _post_slack(config.slack_webhook_url, f"*{title}*\n{message}")

    if config.telegram_bot_token and config.telegram_chat_id:
        _post_telegram(
            config.telegram_bot_token,
            config.telegram_chat_id,
            f"{title}\n\n{message}",
        )


def _send_windows_toast(title: str, message: str) -> None:
    safe_title = title.replace("'", "''")[:80]
    safe_msg = message.replace("'", "''").replace("\n", " ")[:200]
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.Visible = $true; "
        f"$n.ShowBalloonTip(6000, '{safe_title}', '{safe_msg}', "
        "[System.Windows.Forms.ToolTipIcon]::Info); "
        "Start-Sleep -Seconds 1; $n.Dispose()"
    )
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def _post_slack(webhook_url: str, text: str) -> None:
    try:
        httpx.post(webhook_url, json={"text": text}, timeout=10.0)
    except httpx.HTTPError as exc:
        console.print(f"[yellow]Slack alert failed: {exc}[/yellow]")


def _post_telegram(bot_token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        httpx.post(url, json={"chat_id": chat_id, "text": text}, timeout=10.0)
    except httpx.HTTPError as exc:
        console.print(f"[yellow]Telegram alert failed: {exc}[/yellow]")
