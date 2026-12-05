import tempfile
import unittest
from pathlib import Path

from ai_slop_delivery.config import VaultConfig
from ai_slop_delivery.models import CardStatus, VirtualCard
from ai_slop_delivery.vault import CardVault, PasswordVault, VaultError


class TestCardVault(unittest.TestCase):
    def test_dpapi_encrypt_roundtrip_and_allocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault_path = Path(tmp) / "cards_vault.json.enc"
            vault = CardVault(vault_path, VaultConfig(backend="dpapi"))

            card1 = VirtualCard(
                id="priv_01", number="4532015112830366", exp="08/29", cvv="419", limit_usd=55.0
            )
            card2 = VirtualCard(
                id="priv_02", number="4532015112839999", exp="09/29", cvv="822", limit_usd=105.0
            )
            vault.add_card(card1)
            vault.add_card(card2)

            # Verify file on disk is encrypted, not plaintext JSON
            raw_bytes = vault_path.read_bytes()
            self.assertNotIn(b"4532015112830366", raw_bytes)
            self.assertFalse(vault.is_low_stock(threshold=1))

            # Allocate a $105-capable card for Local Kitchen
            allocated = vault.allocate_card("Local Kitchen", required_limit_usd=100.0)
            self.assertEqual(allocated.id, "priv_02")
            self.assertEqual(allocated.status, CardStatus.ASSIGNED)
            self.assertEqual(allocated.assigned_vendor, "Local Kitchen")

            # Now only 1 available card remains -> low stock triggered
            self.assertTrue(vault.is_low_stock(threshold=1))
            self.assertEqual(allocated.masked_number(), "****-****-****-9999")

            # Duplicate ID rejected
            with self.assertRaises(VaultError):
                vault.add_card(card1)

    def test_password_vault_generation_and_encryption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pw_path = Path(tmp) / "passwords.enc"
            pv = PasswordVault(pw_path, VaultConfig(backend="dpapi"))
            pw1 = pv.get_or_create_password("Factor")
            self.assertGreaterEqual(len(pw1), 16)
            self.assertEqual(pv.get_or_create_password("factor"), pw1)
            self.assertNotIn(pw1.encode("utf-8"), pw_path.read_bytes())


if __name__ == "__main__":
    unittest.main()
