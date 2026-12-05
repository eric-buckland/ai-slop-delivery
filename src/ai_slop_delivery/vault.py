"""Encrypted local virtual card vault (cards_vault.json.enc).

Card numbers are never logged or sent to external LLM prompts.
"""

from __future__ import annotations

import json
import secrets
import string
from pathlib import Path
from typing import Optional

from .config import VaultConfig
from .crypto import CryptoError, decrypt_bytes, encrypt_bytes
from .models import CardStatus, CardVaultData, VirtualCard


class VaultError(RuntimeError):
    """Raised when the encrypted card vault cannot be read, written, or allocated."""


class CardVault:
    """Manages encrypted storage and allocation of Privacy.com virtual cards."""

    def __init__(self, vault_path: Path, config: VaultConfig) -> None:
        self.vault_path = vault_path
        self.config = config

    def load(self) -> CardVaultData:
        """Load and decrypt the card vault; returns empty vault if file does not exist."""
        if not self.vault_path.exists():
            return CardVaultData()
        ciphertext = self.vault_path.read_bytes()
        if not ciphertext:
            return CardVaultData()
        try:
            plaintext = decrypt_bytes(
                ciphertext,
                backend=self.config.backend,
                age_identity=self.config.age_identity,
            )
        except CryptoError as exc:
            raise VaultError(str(exc)) from exc
        return CardVaultData.model_validate_json(plaintext.decode("utf-8"))

    def save(self, data: CardVaultData) -> None:
        """Encrypt and atomically write the card vault to disk."""
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data.model_dump(mode="json"), indent=2).encode("utf-8")
        try:
            ciphertext = encrypt_bytes(
                payload,
                backend=self.config.backend,
                age_recipient=self.config.age_recipient,
                gpg_recipient=self.config.gpg_recipient,
            )
        except CryptoError as exc:
            raise VaultError(str(exc)) from exc
        tmp_path = self.vault_path.with_suffix(self.vault_path.suffix + ".tmp")
        tmp_path.write_bytes(ciphertext)
        tmp_path.replace(self.vault_path)

    def add_card(self, card: VirtualCard) -> CardVaultData:
        """Add a new virtual card to the vault, rejecting duplicate IDs."""
        data = self.load()
        if any(c.id == card.id for c in data.cards):
            raise VaultError(f"Card ID '{card.id}' already exists in vault.")
        data.cards.append(card)
        self.save(data)
        return data

    def available_cards(self, max_required_usd: Optional[float] = None) -> list[VirtualCard]:
        """Return available cards, optionally filtered by minimum spend limit."""
        data = self.load()
        cards = [c for c in data.cards if c.status == CardStatus.AVAILABLE]
        if max_required_usd is not None:
            cards = [c for c in cards if c.limit_usd >= max_required_usd]
        return cards

    def is_low_stock(self, threshold: int = 1) -> bool:
        """True when available card count is <= threshold (default: 1)."""
        return len(self.available_cards()) <= threshold

    def allocate_card(self, vendor_name: str, required_limit_usd: float = 55.0) -> VirtualCard:
        """Assign an available virtual card with sufficient limit to a vendor."""
        data = self.load()
        for card in data.cards:
            if card.status == CardStatus.AVAILABLE and card.limit_usd >= required_limit_usd:
                card.status = CardStatus.ASSIGNED
                card.assigned_vendor = vendor_name
                self.save(data)
                return card
        raise VaultError(
            f"No available virtual card with limit >= ${required_limit_usd:.2f}. "
            "Mint new Merchant-Locked cards on Privacy.com and run `aislop vault add`."
        )

    def get_card(self, card_id: str) -> Optional[VirtualCard]:
        """Look up a card by ID."""
        data = self.load()
        for card in data.cards:
            if card.id == card_id:
                return card
        return None

    def mark_exhausted(self, card_id: str) -> None:
        """Mark a card as exhausted after its subscription is canceled."""
        data = self.load()
        for card in data.cards:
            if card.id == card_id:
                card.status = CardStatus.EXHAUSTED
                self.save(data)
                return
        raise VaultError(f"Card ID '{card_id}' not found.")


def _generate_strong_password(length: int = 20) -> str:
    """Generate a random password meeting uppercase, lowercase, digit, and symbol rules."""
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
    required = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice("!@#$%^&*"),
    ]
    rest = [secrets.choice(alphabet) for _ in range(max(0, length - len(required)))]
    chars = required + rest
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


class PasswordVault:
    """Stores per-vendor generated signup passwords encrypted at rest (data/passwords.enc)."""

    def __init__(self, path: Path, config: VaultConfig) -> None:
        self.path = path
        self.config = config

    def load_all(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        ciphertext = self.path.read_bytes()
        if not ciphertext:
            return {}
        try:
            plaintext = decrypt_bytes(
                ciphertext,
                backend=self.config.backend,
                age_identity=self.config.age_identity,
            )
        except CryptoError as exc:
            raise VaultError(str(exc)) from exc
        return dict(json.loads(plaintext.decode("utf-8")))

    def save_all(self, passwords: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(passwords, indent=2).encode("utf-8")
        try:
            ciphertext = encrypt_bytes(
                payload,
                backend=self.config.backend,
                age_recipient=self.config.age_recipient,
                gpg_recipient=self.config.gpg_recipient,
            )
        except CryptoError as exc:
            raise VaultError(str(exc)) from exc
        tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp_path.write_bytes(ciphertext)
        tmp_path.replace(self.path)

    def get_or_create_password(self, vendor_name: str) -> str:
        """Return existing password for vendor, or generate and encrypt a new one."""
        key = vendor_name.strip().lower()
        all_pw = self.load_all()
        if key not in all_pw:
            all_pw[key] = _generate_strong_password()
            self.save_all(all_pw)
        return all_pw[key]
