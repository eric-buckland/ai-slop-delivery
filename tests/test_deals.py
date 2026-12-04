import tempfile
import unittest
from pathlib import Path

from ai_slop_delivery.deals import parse_reddit_listing, rank_eligible_deals
from ai_slop_delivery.ledger import SubscriptionLedger


class TestDeals(unittest.TestCase):
    def test_parse_and_rank_reddit_listing(self) -> None:
        sample_payload = {
            "data": {
                "children": [
                    {
                        "data": {
                            "title": "Factor 50% off Box 1 + free breakfast",
                            "selftext": "Use code FACTOR50 at https://www.factor75.com/plans",
                            "score": 42,
                            "created_utc": 1764800000,
                            "permalink": "/r/mealkits/comments/abc/factor",
                        }
                    },
                    {
                        "data": {
                            "title": "EveryPlate free box code!",
                            "selftext": "Free box referral: https://www.everyplate.com/freebox",
                            "score": 80,
                            "created_utc": 1764800100,
                            "permalink": "/r/mealkits/comments/def/everyplate",
                        }
                    },
                ]
            }
        }
        candidates = parse_reddit_listing(sample_payload, "mealkits")
        self.assertEqual(len(candidates), 2)
        brands = {c.brand for c in candidates}
        self.assertEqual(brands, {"Factor", "EveryPlate"})

        with tempfile.TemporaryDirectory() as tmp:
            ledger = SubscriptionLedger(Path(tmp) / "subscriptions.db")
            ranked = rank_eligible_deals(candidates, ledger)
            self.assertTrue(len(ranked) >= 2)
            # Free box EveryPlate should rank highest
            self.assertEqual(ranked[0][0].brand, "EveryPlate")
            self.assertTrue(ranked[0][1])


if __name__ == "__main__":
    unittest.main()
