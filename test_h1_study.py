import unittest

import h1_study as h


class Helpers(unittest.TestCase):
    def test_num(self):
        self.assertEqual(h.num("1.5"), 1.5)
        for bad in (None, "", "x", float("nan"), float("inf")):
            self.assertIsNone(h.num(bad))

    def test_excess_gap(self):
        self.assertAlmostEqual(h.excess_gap(100, 105, 400, 404), .04)
        self.assertIsNone(h.excess_gap(0, 105, 400, 404))
        self.assertIsNone(h.excess_gap(100, None, 400, 404))

    def test_gap_z(self):
        self.assertIsNone(h.gap_z(.1, [0.0]))
        self.assertIsNone(h.gap_z(.1, [0.0, 0.0]))
        self.assertAlmostEqual(h.gap_z(.02, [0.0, 0.01, -0.01]), .02/.00816496580927726)
        self.assertIsNone(h.gap_z(None, [0.0, 0.01]))

    def test_direction_boundary(self):
        self.assertEqual(h.direction(1.49), 0)
        self.assertEqual(h.direction(1.5), 1)
        self.assertEqual(h.direction(-1.5), -1)
        self.assertEqual(h.direction(None), 0)

    def test_beta(self):
        self.assertIsNone(h.beta([.01]*5, [.01]*5))
        stock = [2*x for x in [.01, -.02, .03, .0, .015, .01, -.01, .02, .005, -.005,
                               .011, -.012, .021, .003, .007, -.004, .009, .013, -.006, .002]]
        spy = [.01, -.02, .03, .0, .015, .01, -.01, .02, .005, -.005,
               .011, -.012, .021, .003, .007, -.004, .009, .013, -.006, .002]
        self.assertAlmostEqual(h.beta(stock, spy), 2.0)

    def test_items(self):
        self.assertTrue(h.eligible_items(["1.01"]))
        self.assertTrue(h.eligible_items(["5.02", "9.01"]))
        self.assertFalse(h.eligible_items(["1.01", "2.02"]))
        self.assertFalse(h.eligible_items(["7.01"]))
        self.assertFalse(h.eligible_items(["1.01"], form="10-Q"))
        self.assertFalse(h.eligible_items([]))

    def test_security_eligible(self):
        self.assertTrue(h.security_eligible(10, 25e6, 20, 60))
        self.assertFalse(h.security_eligible(9.99, 25e6, 20, 60))
        self.assertFalse(h.security_eligible(10, 24e6, 20, 60))
        self.assertFalse(h.security_eligible(10, 25e6, 19, 60))
        self.assertFalse(h.security_eligible(10, 25e6, 20, 59))
        self.assertFalse(h.security_eligible(None, 25e6, 20, 60))


class Windows(unittest.TestCase):
    def test_window_returns_never_fabricates(self):
        out = h.window_returns({"open": 100, "close": 110})
        self.assertAlmostEqual(out["open_to_close"], .1)
        self.assertNotIn("close_to_3", out)
        self.assertNotIn("prior_close_to_open", out)

    def test_daily_mode_drops_intraday_windows(self):
        prices = dict(prior_close=100, open=105, p955=105.5, p945=106, close=107,
                      spy_prior_close=400, spy_open=402, spy_p955=402.5, history=[0, .01, -.01])
        strict = h.event_returns(prices, h.STRICT_CLOCK)
        daily = h.event_returns(prices, h.DAILY_CLOCK)
        self.assertEqual(strict["clock"], h.STRICT_CLOCK)
        self.assertEqual(daily["clock"], h.DAILY_CLOCK)
        self.assertIn("open_to_0945", strict["windows"])
        self.assertNotIn("open_to_0945", daily["windows"])
        self.assertIn("open_to_close", daily["windows"])

    def test_no_direction_no_windows(self):
        out = h.event_returns(dict(prior_close=100, open=100.1,
                                   spy_prior_close=400, spy_open=400, history=[0, .01]), h.DAILY_CLOCK)
        self.assertEqual(out["direction"], 0)
        self.assertEqual(out["windows"], {})

    def test_signed_excess(self):
        self.assertAlmostEqual(h.signed_excess(1, .05, .01, 1.5), .035)
        self.assertAlmostEqual(h.signed_excess(-1, .05, .01, 1.5), -.035)
        self.assertIsNone(h.signed_excess(0, .05, .01, 1.5))
        self.assertIsNone(h.signed_excess(1, .05, .01, None))


class Matching(unittest.TestCase):
    EVENT = dict(date="2024-06-12", issuer="A", z=2.0, volume=1e6, sigma=.02, sic="7370", id="E")

    def control(self, **kw):
        base = dict(date="2024-06-12", issuer="B", z=1.8, volume=1.1e6, sigma=.021, sic="7371", id="C1")
        base.update(kw)
        return base

    def test_requires_same_date_sign_issuer(self):
        self.assertIsNone(h.match(self.EVENT, [self.control(date="2024-06-13")]))
        self.assertIsNone(h.match(self.EVENT, [self.control(issuer="A")]))
        self.assertIsNone(h.match(self.EVENT, [self.control(z=-1.8)]))

    def test_rejects_far_terms(self):
        self.assertIsNone(h.match(self.EVENT, [self.control(volume=1e7)]))
        self.assertIsNone(h.match(self.EVENT, [self.control(sigma=.2)]))

    def test_requires_event_move(self):
        self.assertIsNone(h.match(dict(self.EVENT, z=1.0), [self.control()]))

    def test_picks_lowest_score(self):
        close = self.control(id="C1", volume=1.0e6, sigma=.02, sic="7370")
        far = self.control(id="C2", volume=1.2e6, sigma=.022, sic="9000")
        self.assertEqual(h.match(self.EVENT, [far, close])["id"], "C1")


class Summaries(unittest.TestCase):
    def test_describe(self):
        self.assertEqual(h.describe([None])["n"], 0)
        d = h.describe([1, -1, 2])
        self.assertEqual((d["n"], d["median"], d["positive"]), (3, 1, 2/3))

    def test_clustered_se_degenerate(self):
        self.assertIsNone(h.clustered_se([1], ["a"], ["m"]))
        self.assertIsNone(h.clustered_se([1, 2], ["a", "a"], ["m", "m"]))
        self.assertGreater(h.clustered_se([1, -1, 2, -2], ["a", "a", "b", "b"], ["m1", "m2", "m1", "m2"]), 0)

    def test_paired_effect(self):
        out = h.paired_effect([.1, .2, None], [.05, .1, .3])
        self.assertEqual(out["n"], 2)
        self.assertAlmostEqual(out["mean"], .075)


class Audit(unittest.TestCase):
    ROWS = [dict(acc="1", form="8-K", accepted="2024-06-11T16:00:00-04:00", side="bullish"),
            dict(acc="2", form="10-Q", accepted="2025-02-01T16:00:00-05:00"),
            dict(acc="3", form="8-K", accepted="2026-03-01T16:00:00-05:00")]

    def test_counts_and_verdict(self):
        out = h.audit(self.ROWS, {"1": {"entry": 10}})
        self.assertEqual(out["counts"]["filings"], 3)
        self.assertEqual(out["counts"]["form_8k"], 2)
        self.assertEqual(out["counts"]["directional"], 1)
        self.assertEqual(out["counts"]["prior_close_available"], 1)
        self.assertEqual(out["counts"]["h1_item_match"], 0)
        self.assertEqual(out["h1_verdict"], "untestable_now")
        self.assertIn("no item-matched 8-K events", out["blocking"])

    def test_item_match_still_needs_quotes(self):
        rows = [dict(self.ROWS[0], item_numbers=["1.01"])]
        self.assertEqual(h.audit(rows)["h1_verdict"], "untestable_now")
        self.assertEqual(h.audit(rows, intraday_available=True, history_available=True)["h1_verdict"], "testable")

    def test_render(self):
        text = h.render_audit(h.audit(self.ROWS))
        self.assertIn("H1 data audit", text)
        self.assertIn("untestable_now", text)
        self.assertIn("| 2024 |", text)


class Run(unittest.TestCase):
    def prices(self, **kw):
        base = dict(prior_close=100, open=105, p955=105, p945=106, close=107,
                    c1=108, c3=109, c5=110, o1=108, o3=109, o5=110,
                    spy_prior_close=400, spy_open=402, spy_p955=402.5,
                    history=[0, .01, -.01])
        base.update(kw)
        return base

    def test_runner_and_matching(self):
        event = dict(self.prices(), date="2024-06-12", issuer="A", volume=1e6,
                     sigma=.02, sic="7370", id="E")
        control = dict(self.prices(), date="2024-06-12", issuer="B", volume=1e6,
                       sigma=.02, sic="7371", id="C")
        out = h.run([event], [control], h.DAILY_CLOCK)
        self.assertEqual(out["n_qualified"], 1)
        self.assertEqual(out["matched_n"], 1)
        self.assertEqual(out["matched"]["open_to_close"]["n"], 1)

    def test_runner_requires_clock(self):
        event = dict(self.prices(p955=None), date="2024-06-12", issuer="A",
                     volume=1e6, sigma=.02, sic="7370", id="E")
        self.assertEqual(h.run([event], None, h.STRICT_CLOCK)["n_qualified"], 0)


if __name__ == "__main__":
    unittest.main()
