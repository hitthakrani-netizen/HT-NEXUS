import unittest

from market_pulse import build_market_pulse


class MarketPulseTests(unittest.TestCase):
    def test_breadth_and_turnover_are_derived_from_valid_quotes(self):
        universe = [
            {"symbol": "AAA", "sector": "BANK"},
            {"symbol": "BBB", "sector": "BANK"},
            {"symbol": "CCC", "sector": "IT"},
        ]
        quotes = {
            "AAA": {"last_price": 100, "net_change_pct": 2, "volume": 1000,
                    "depth": {"buy": [{"quantity": 300}], "sell": [{"quantity": 100}]}},
            "BBB": {"last_price": 50, "net_change_pct": -1, "volume": 2000,
                    "depth": {"buy": [{"quantity": 100}], "sell": [{"quantity": 300}]}},
            "CCC": {"last_price": 20, "net_change_pct": 0, "volume": 500},
        }
        result = build_market_pulse(quotes, universe)
        self.assertEqual(result["status"], "AVAILABLE")
        self.assertEqual((result["advances"], result["declines"], result["unchanged"]), (1, 1, 1))
        self.assertEqual(result["stocks_covered"], 3)
        self.assertEqual(result["sector_coverage"], 3)
        self.assertEqual(result["top_gainers"][0]["Stock"], "AAA")
        self.assertAlmostEqual(result["turnover_imbalance_pct"], 0.0, places=1)

    def test_missing_or_invalid_quotes_are_not_fabricated(self):
        result = build_market_pulse({"AAA": {"last_price": 0}}, [{"symbol": "AAA"}])
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertEqual(result["stocks_covered"], 0)

    def test_unknown_sector_is_not_reported_as_sector_strength(self):
        result = build_market_pulse(
            {"AAA": {"last_price": 10, "net_change_pct": 1, "volume": 100}},
            [{"symbol": "AAA", "sector": "UNKNOWN"}],
        )
        self.assertEqual(result["sector_coverage"], 0)
        self.assertEqual(result["sector_strength"], [])

    def test_depth_is_optional_and_never_fabricated(self):
        result = build_market_pulse(
            {"AAA": {"last_price": 10, "net_change_pct": 0, "volume": 100}},
            [{"symbol": "AAA"}],
        )
        self.assertIsNone(result["depth_imbalance_pct"])
        self.assertEqual(result["bid_qty_5l"], 0)
        self.assertEqual(result["ask_qty_5l"], 0)


if __name__ == "__main__":
    unittest.main()


    def test_market_pulse_accepts_exchange_scoped_scan_keys(self):
        universe = [
            {"symbol": "AAA", "exchange": "NSE", "scan_key": "NSE:AAA"},
            {"symbol": "AAA", "exchange": "BSE", "scan_key": "BSE:AAA"},
        ]
        quotes = {
            "NSE:AAA": {"last_price": 100, "net_change_pct": 1, "volume": 1000},
            "BSE:AAA": {"last_price": 101, "net_change_pct": 2, "volume": 2000},
        }
        result = build_market_pulse(quotes, universe)
        self.assertEqual(result["status"], "AVAILABLE")
        self.assertEqual(result["stocks_covered"], 2)
        self.assertEqual({row["Exchange"] for row in result["top_gainers"]}, {"NSE", "BSE"})
