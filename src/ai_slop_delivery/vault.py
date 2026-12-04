"""Encrypted local virtual card vault (cards_vault.json).

Supports Windows DPAPI (built-in, zero external dependencies), `age`, and `gpg`.
Card numbers are never logged or sent to external LLM prompts.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import subprocess
from pathlib import Path
from typing import Optional

from .config import VaultConfig
from .models import CardStatus, CardVaultData, VirtualCard


class VaultError(RuntimeError):
    """Raised when the encrypted card vault cannot be read, written, or allocated."""


# ---------------------------------------------------------------------------
# Windows DPAPI helpers
# ---------------------------------------------------------------------------

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _dpapi_protect(plaintext: bytes) -> bytes:
    if not hasattr(ctypes, "windll"):
        raise VaultError("DPAPI backend is only available on Windows; use 'age' or 'gpg'.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    in_blob = _DATA_BLOB(len(plaintext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DATA_BLOB()
    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "ai-slop-delivery-vault",
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise VaultError(f"CryptProtectData failed (error={ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if not hasattr(ctypes, "windll"):
        raise VaultError("DPAPI backend is only available on Windows; use 'age' or 'gpg'.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    in_blob = _DATA_BLOB(len(ciphertext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise VaultError(f"CryptUnprotectData failed (error={ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


# ---------------------------------------------------------------------------
# age / gpg CLI helpers
# ---------------------------------------------------------------------------

def _run_crypto_cli(cmd: list[str], stdin_bytes: bytes) -> bytes:
    try:
        proc = subprocess.run(cmd, input=stdin_bytes, capture_output=True, check=True)
        return proc.stdout
    except FileNotFoundError as exc:
        raise VaultError(f"Encryption tool '{cmd[0]}' not found on PATH.") from exc
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode("utf-8", errors="replace").strip()
        raise VaultError(f"'{cmd[0]}' failed: {stderr}") from exc


# ---------------------------------------------------------------------------
# CardVault
# ---------------------------------------------------------------------------

class CardVault:
    """Manages encrypted storage and allocation of Privacy.com virtual cards."""

    def __init__(self, vault_path: Path, config: VaultConfig) -> None:
        self.vault_path = vault_path
        self.config = config

    def _encrypt(self, plaintext: bytes) -> bytes:
        backend = self.config.backend.lower()
        if backend == "dpapi":
            return _dpapi_protect(plaintext)
        if backend == "age":
            if not self.config.age_recipient:
                raise VaultError("vault.age_recipient must be set for 'age' backend.")
            return _run_crypto_cli(["age", "-r", self.config.age_recipient], plaintext)
        if backend == "gpg":
            if not self.config.gpg_recipient:
                raise VaultError("vault.gpg_recipient must be set for 'gpg' backend.")
            return _run_crypto_cli(
                ["gpg", "--batch", "--yes", "--encrypt", "-r", self.config.gpg_recipient],
                plaintext,
            )
        raise VaultError(f"Unsupported vault backend: {self.config.backend}")

    def _decrypt(self, ciphertext: bytes) -> bytes:
        backend = self.config.backend.lower()
        if backend == "dpapi":
            return _dpapi_unprotect(ciphertext)
        if backend == "age":
            if not self.config.age_identity:
                raise VaultError("vault.age_identity must be set for 'age' backend.")
            return _run_crypto_cli(["age", "-d", "-i", self.config.age_identity], ciphertext)
        if backend == "gpg":
            return _run_crypto_cli(["gpg", "--batch", "--yes", "--decrypt"], ciphertext)
        raise VaultError(f"Unsupported vault backend: {self.config.backend}")

    def load(self) -> CardVaultData:
        """Load and decrypt the card vault; returns empty vault if file does not exist."""
        if not self.vault_path.exists():
            return CardVaultData()
        ciphertext = self.vault_path.read_bytes()
        if not ciphertext:
            return CardVaultData()
        plaintext = self._decrypt(ciphertext)
        return CardVaultData.model_validate_json(plaintext.decode("utf-8"))

    def save(self, data: CardVaultData) -> None:
        """Encrypt and atomically write the card vault to disk."""
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data.model_dump(mode="json"), indent=2).encode("utf-8")
        ciphertext = self._encrypt(payload)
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
