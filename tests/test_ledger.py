import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ai_slop_delivery.ledger import LedgerError, SubscriptionLedger
from ai_slop_delivery.models import SubscriptionStatus


class TestSubscriptionLedger(unittest.TestCase):
    def test_lifecycle_and_guardrails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = SubscriptionLedger(Path(tmp) / "subscriptions.db")
            t0 = datetime(2026, 1, 4, 17, 0, tzinfo=timezone.utc)

            # Stage and order Factor
            ledger.record_staged("Factor", "HelloFresh Group", "you+factor@gmail.com", "priv_01", now=t0)
            ledger.mark_ordered("Factor", box_1_total=48.50, now=t0)

            # Guardrail: cannot cancel while ORDERED
            can, reason = ledger.can_cancel("Factor")
            self.assertFalse(can)
            self.assertIn("ORDERED", reason)
            with self.assertRaises(LedgerError):
                ledger.mark_canceled("Factor", now=t0)

            # Shipped -> sets 90-day cooldown and allows cancel
            t_ship = t0 + timedelta(days=3)
            rec = ledger.mark_shipped("Factor", "FedEx", "123456789012", cooldown_days=90, now=t_ship)
            self.assertEqual(rec.status, SubscriptionStatus.SHIPPED)
            self.assertEqual(rec.cooldown_until, t_ship + timedelta(days=90))

            can, _ = ledger.can_cancel("Factor")
            self.assertTrue(can)
            canceled = ledger.mark_canceled("Factor", now=t_ship + timedelta(hours=1))
            self.assertEqual(canceled.status, SubscriptionStatus.CANCELED)

            # Guardrail: Factor in 90-day cooldown at day 30
            ok, msg = ledger.check_eligibility("Factor", "HelloFresh Group", now=t_ship + timedelta(days=30))
            self.assertFalse(ok)
            self.assertIn("cooldown", msg)

            # Guardrail: Green Chef (same HelloFresh Group) blocked within 21 days
            ok_gc, msg_gc = ledger.check_eligibility(
                "Green Chef", "HelloFresh Group", parent_spacing_days=21, now=t_ship + timedelta(days=10)
            )
            self.assertFalse(ok_gc)
            self.assertIn("Parent company", msg_gc)

            # After 22 days, Green Chef is eligible
            ok_gc_later, _ = ledger.check_eligibility(
                "Green Chef", "HelloFresh Group", parent_spacing_days=21, now=t_ship + timedelta(days=22)
            )
            self.assertTrue(ok_gc_later)


if __name__ == "__main__":
    unittest.main()
