import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

from ai_slop_delivery.config import load_config
from ai_slop_delivery.ui import make_handler


class TestSetupUI(unittest.TestCase):
    def test_ui_api_state_config_and_vault(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cfg_path))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # Save config via POST /api/config
                cfg_payload = {
                    "user": {"base_email": "alice@gmail.com", "alias_prefix": "meals-", "full_name": "Alice", "phone": "555-123-4567"},
                    "address": {"street": "100 Main St", "unit": "2B", "city": "Portland", "state": "OR", "zip_code": "97201"},
                    "dietary": {"optimization_mode": "lowest_price_per_meal", "max_cost_per_meal_usd": 5.5, "min_protein_g": None, "default_meals": None, "excluded_ingredients": ["shrimp"], "prefer_ready_to_eat": True},
                    "imap_host": "imap.mail.me.com",
                    "imap_mailbox": "MealBoxes",
                    "imap_username": "alice@gmail.com",
                    "imap_password": "secret-app-password",
                    "notifications": {"slack_webhook_url": "", "telegram_bot_token": "", "telegram_chat_id": "", "desktop_alert": False},
                }
                req = Request(
                    f"{base}/api/config",
                    data=json.dumps(cfg_payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(req) as resp:
                    self.assertEqual(resp.status, 200)

                enc_cfg = Path(tmp) / "data" / "config.enc"
                self.assertTrue(enc_cfg.exists())
                self.assertFalse(cfg_path.exists())
                raw_enc = enc_cfg.read_bytes()
                self.assertNotIn(b"alice@gmail.com", raw_enc)
                self.assertNotIn(b"secret-app-password", raw_enc)

                loaded = load_config(cfg_path)
                self.assertEqual(loaded.user.base_email, "alice@gmail.com")
                self.assertEqual(loaded.email_alias_for("Factor"), "alice+meals-factor@gmail.com")
                self.assertEqual(loaded.address.city, "Portland")
                self.assertEqual(loaded.dietary.optimization_mode, "lowest_price_per_meal")
                self.assertEqual(loaded.dietary.max_cost_per_meal_usd, 5.5)
                self.assertIsNone(loaded.dietary.min_protein_g)
                self.assertIsNone(loaded.dietary.default_meals)
                self.assertEqual(loaded.imap.host, "imap.mail.me.com")
                self.assertEqual(loaded.imap.mailbox, "MealBoxes")
                self.assertEqual(loaded.imap.password, "secret-app-password")

                # Add virtual card via POST /api/vault/add
                card_payload = {
                    "id": "priv_01",
                    "number": "4532015112830366",
                    "exp": "08/29",
                    "cvv": "419",
                    "limit_usd": 55.0,
                }
                req2 = Request(
                    f"{base}/api/vault/add",
                    data=json.dumps(card_payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(req2) as resp2:
                    self.assertEqual(resp2.status, 200)

                # Verify GET /api/state returns masked card, never raw number
                with urlopen(f"{base}/api/state") as resp3:
                    state = json.loads(resp3.read().decode("utf-8"))
                self.assertEqual(state["status"]["available_cards"], 1)
                self.assertEqual(state["cards"][0]["masked"], "****-****-****-0366")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
