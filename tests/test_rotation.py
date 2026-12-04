import tempfile
import unittest
from pathlib import Path

from ai_slop_delivery.ledger import SubscriptionLedger
from ai_slop_delivery.rotation import ROTATION_SCHEDULE, pick_next_eligible_vendor


class TestRotation(unittest.TestCase):
    def test_rotation_skips_parent_conflict_and_prioritizes_winback(self) -> None:
        self.assertEqual(len(ROTATION_SCHEDULE), 12)
        with tempfile.TemporaryDirectory() as tmp:
            ledger = SubscriptionLedger(Path(tmp) / "subscriptions.db")

            # Fresh ledger -> Week 1 Factor
            nxt = pick_next_eligible_vendor(ledger)
            self.assertIsNotNone(nxt)
            self.assertEqual(nxt[0].vendor_name, "Factor")

            # After Factor is staged/ordered, Week 2 CookUnity is next (different parent)
            ledger.record_staged("Factor", "HelloFresh Group", "you+factor@gmail.com", "priv_01")
            nxt2 = pick_next_eligible_vendor(ledger)
            self.assertIsNotNone(nxt2)
            self.assertEqual(nxt2[0].vendor_name, "CookUnity")

            # If Factor gets a win-back offer, it is prioritized
            ledger.mark_ordered("Factor", 45.0)
            ledger.mark_shipped("Factor", "FedEx", "999888777666")
            ledger.mark_canceled("Factor")
            ledger.mark_winback_ready("Factor", "COMEBACK50", 50)
            nxt3 = pick_next_eligible_vendor(ledger)
            self.assertIsNotNone(nxt3)
            self.assertEqual(nxt3[0].vendor_name, "Factor")
            self.assertIn("COMEBACK50", nxt3[1])


if __name__ == "__main__":
    unittest.main()
