"""Configuration loader for AI Slop Delivery."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field


class UserConfig(BaseModel):
    base_email: str = "you@gmail.com"
    full_name: str = "Your Name"
    phone: str = "555-555-0100"


class AddressConfig(BaseModel):
    street: str = ""
    unit: str = ""
    city: str = ""
    state: str = ""
    zip_code: str = ""


class DietaryConfig(BaseModel):
    min_protein_g: int = 35
    excluded_ingredients: list[str] = Field(default_factory=lambda: ["seafood", "shellfish"])
    default_meals: int = 6
    prefer_ready_to_eat: bool = True


class GuardrailsConfig(BaseModel):
    cooldown_days: int = 90
    parent_spacing_days: int = 21
    low_stock_card_threshold: int = 1
    default_card_cap_usd: float = 55.0
    local_kitchen_card_cap_usd: float = 120.0
    winback_min_discount_pct: int = 40


class VaultConfig(BaseModel):
    backend: str = "dpapi"  # "dpapi", "age", or "gpg"
    vault_path: str = "data/cards_vault.json.enc"
    age_recipient: str = ""
    age_identity: str = ""
    gpg_recipient: str = ""


class ImapConfig(BaseModel):
    host: str = "imap.gmail.com"
    port: int = 993
    username: str = ""
    password_env: str = "AISLOP_IMAP_PASSWORD"
    mailbox: str = "INBOX"


class NotificationsConfig(BaseModel):
    slack_webhook_url: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    desktop_alert: bool = True


class BrowserConfig(BaseModel):
    profile_dir: str = "data/browser_profile"
    headless: bool = False
    slow_mo_ms: int = 50


class AppConfig(BaseModel):
    """Top-level application configuration."""

    root_dir: Path = Field(default_factory=Path.cwd)
    db_path: str = "data/subscriptions.db"
    user: UserConfig = Field(default_factory=UserConfig)
    address: AddressConfig = Field(default_factory=AddressConfig)
    dietary: DietaryConfig = Field(default_factory=DietaryConfig)
    guardrails: GuardrailsConfig = Field(default_factory=GuardrailsConfig)
    vault: VaultConfig = Field(default_factory=VaultConfig)
    imap: ImapConfig = Field(default_factory=ImapConfig)
    notifications: NotificationsConfig = Field(default_factory=NotificationsConfig)
    browser: BrowserConfig = Field(default_factory=BrowserConfig)

    def resolve_path(self, rel_or_abs: str | Path) -> Path:
        p = Path(rel_or_abs)
        return p if p.is_absolute() else (self.root_dir / p)

    @property
    def resolved_db_path(self) -> Path:
        return self.resolve_path(self.db_path)

    @property
    def resolved_vault_path(self) -> Path:
        return self.resolve_path(self.vault.vault_path)

    @property
    def resolved_browser_profile(self) -> Path:
        return self.resolve_path(self.browser.profile_dir)

    def email_alias_for(self, vendor_name: str) -> str:
        """Generate a +alias email for the given vendor (e.g. you+factor@gmail.com)."""
        slug = "".join(ch for ch in vendor_name.lower() if ch.isalnum())
        local, sep, domain = self.user.base_email.partition("@")
        if not sep:
            return f"{self.user.base_email}+{slug}"
        base_local = local.split("+", 1)[0]
        return f"{base_local}+{slug}@{domain}"


def load_config(config_path: Optional[Path] = None) -> AppConfig:
    """Load config.toml if present, otherwise return defaults anchored at cwd."""
    if config_path is None:
        config_path = Path.cwd() / "config.toml"
    if not config_path.exists():
        return AppConfig(root_dir=config_path.parent)
    with config_path.open("rb") as f:
        raw = tomllib.load(f)
    raw["root_dir"] = config_path.parent
    return AppConfig.model_validate(raw)
