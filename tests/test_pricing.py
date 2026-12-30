import unittest

from app.pricing import selling_price_idr


class PricingTests(unittest.TestCase):
    def test_fixed_markup_is_per_unit(self):
        self.assertEqual(selling_price_idr(5000), 15000)
        self.assertEqual(selling_price_idr(235000), 245000)
        self.assertIsNone(selling_price_idr(None))


if __name__ == "__main__":
    unittest.main()
