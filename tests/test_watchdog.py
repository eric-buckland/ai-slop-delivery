import unittest

from ai_slop_delivery.watchdog import classify_email, match_vendor_from_recipient


class TestWatchdog(unittest.TestCase):
    def test_alias_matching_and_classification(self) -> None:
        aliases = {
            "you+factor@gmail.com": "Factor",
            "you+cookunity@gmail.com": "CookUnity",
        }
        self.assertEqual(
            match_vendor_from_recipient("Eric <you+factor@gmail.com>", aliases),
            "Factor",
        )

        shipped = classify_email(
            "Your Factor box is on the way!",
            "Shipped via FedEx tracking 123456789012.",
            "Factor",
        )
        self.assertEqual(shipped.kind, "SHIPPED")
        self.assertEqual(shipped.carrier, "FedEx")
        self.assertEqual(shipped.tracking_number, "123456789012")

        canceled = classify_email(
            "Cancellation Confirmation",
            "Your subscription has been canceled effective immediately.",
            "Factor",
        )
        self.assertEqual(canceled.kind, "CANCELED")

        winback = classify_email(
            "We miss you! Come back for 50% off",
            "Use code BACK50 to get 50% off your next box.",
            "Factor",
            min_winback_pct=40,
        )
        self.assertEqual(winback.kind, "WINBACK")
        self.assertEqual(winback.discount_pct, 50)
        self.assertEqual(winback.winback_code, "BACK50")


if __name__ == "__main__":
    unittest.main()
