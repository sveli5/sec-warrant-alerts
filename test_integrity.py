from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import backtest
import historical_marks as hm
import integrity
import study
from test_backtest import R, D, Q

V = study.INTEGRITY_VERSION
EVENT = dict(R, strategy_version=V)


class FilingTests(unittest.TestCase):
    def test_as_filed_common_only(self):
        page = integrity.sec.Page("""
        <tr><td>Class A Common Stock</td><td>CMPO</td><td>Nasdaq Global Market</td></tr>
        <tr><td>Warrants for common stock</td><td>CMPOW</td><td>Nasdaq</td></tr>""")
        self.assertEqual(integrity.common_symbol(page), "CMPO")
        page.rows.append(("Class B common stock ALT NYSE", []))
        self.assertIsNone(integrity.common_symbol(page))
        self.assertIsNone(integrity.common_symbol(integrity.sec.Page("No stock listed")))

    def test_exchange_and_stale(self):
        m = dict(kind="shares", evidence="the Company issued 2,471,738 shares of common stock")
        day = date(2023, 8, 10)
        def reason(prefix="", suffix=""):
            return integrity.freshness(prefix + m["evidence"] + suffix, m, day)
        self.assertEqual(reason(suffix=" in exchange for 9,887,035 warrants."), "non_cash_exchange")
        self.assertEqual(reason("On June 22, 2023, "), "stale_date")
        self.assertEqual(reason("As previously disclosed, "), "previously_disclosed")
        self.assertEqual(reason("On 2023-08-11 "), "future_date")
        self.assertEqual(reason(), "undated_issuance")
        self.assertEqual(reason("On August 9, 2023, "), "no_stale_cue")
        self.assertEqual(integrity.freshness("unrelated", m, day), "evidence_not_found")

    def test_replay_preserves_source_and_does_not_use_current_map(self):
        acc = "0001104659-22-113967"
        url = "https://www.sec.gov/Archives/edgar/data/1823144/000110465922113967/"
        row = dict(R, acc=acc, cik="1823144", form="8-K", ticker="GPGI",
                   url=url+acc+"-index.htm", metrics=[dict(kind="guidance_text", evidence="Raises 2022 Guidance")])
        index = b'<tr><td>1 8-K</td><td><a href="stock.htm">stock.htm</a></td></tr>'
        body = b'<tr>Common Stock CMPO Nasdaq</tr> Raises 2022 Guidance'
        with patch.object(integrity.sec, "fetch", side_effect=[index,body]):
            check = integrity.audit(row)
        self.assertEqual(check["ticker"], "CMPO")
        self.assertIsNone(check["exclusion"])
        self.assertEqual(row["ticker"], "GPGI")
        with patch.object(integrity.sec, "fetch", side_effect=[index,b"Raises 2022 Guidance"]):
            self.assertEqual(integrity.audit(row)["exclusion"],"no_unique_stock_symbol")

    def test_old_release_dateline(self):
        m=dict(kind="guidance_text",evidence="Raises 2022 Guidance")
        body="Acme Raises 2022 Guidance Chicago, November 2, 2022 -- Acme Inc."
        self.assertEqual(integrity.freshness(body,m,date(2022,11,9)), "stale_date")
        self.assertEqual(integrity.freshness(body,m,date(2022,11,2)), "no_stale_cue")

    def test_filing_url_scope(self):
        with self.assertRaises(ValueError):
            integrity.primary_url(dict(url="https://www.sec.gov/Archives/x/x.htm", form="8-K"),
                integrity.sec.Page('<tr>1 8-K<a href="https://example.org/x.htm">x</a></tr>'))


class SelectionTests(unittest.TestCase):
    def test_distant_monthly(self):
        chain=[dict(Q,strike=80),dict(Q,expiration="2024-06-26")]
        self.assertEqual(hm.strategy(chain,100,"call",D["0"],"atm",V)["strike"],100)
        self.assertEqual(hm.strategy(chain,100,"call",D["0"],"atm")["strike"],80)

    def test_distance_and_spread_reasons(self):
        for chain, reason in [([],"empty_entry_chain"), ([dict(Q,strike=103)],"no_close_strike"),
                              ([dict(Q,bid=0)],"invalid_quote"),([dict(Q,bid=1)],"spread_rejected")]:
            audit={}
            self.assertIsNone(hm.strategy(chain,100,"call",D["0"],"atm",V,audit))
            self.assertEqual(audit["missing_reason"],reason)
        for side, sign in [("put",-1),("call",1)]:
            for style,distance in [("atm",2.5),("otm",5)]:
                q=dict(Q,strike=100+sign*distance,call_put=side)
                self.assertIsNotNone(hm.strategy([q],100,side,D["0"],style,V))
                self.assertIsNone(hm.strategy([dict(q,strike=q["strike"]+sign*.01)],100,side,D["0"],style,V))

    def test_truncation_survives_resolve(self):
        def query(db,sql):
            if db=="stocks":
                return [dict(act_symbol="ABC",date=D[n],close=100) for n in ("-1","0")]
            return [Q]*hm.LIMIT
        marks={}
        backtest.resolve([EVENT],marks,float("inf"),lambda r:hm.load_market(r,query),version=V)
        self.assertEqual(marks["A"]["rejected_truncated_query"],5000)
        self.assertIn("quote_error",marks["A"])
        self.assertNotIn("atm3",marks["A"])
        backtest.resolve([EVENT],marks,float("inf"),lambda r:dict(status="observed"),version=V)
        self.assertNotIn("quote_error",marks["A"])
        self.assertIn("quote_error",marks["A"]["prior_attempts"][0])

    def test_coverage(self):
        for responses, expected in [([[Q]], "no_entry_side_dte"),([[],[Q]], "symbol_absent"),
                                    ([[],[]], "date_absent"),([TimeoutError()], "probe_error_TimeoutError")]:
            self.assertEqual(hm.coverage(Mock(side_effect=responses),"ABC",D["0"],[]),expected)

    def test_replay_isolation(self):
        with patch.dict("sys.modules", exchange_calendars=Mock()), tempfile.TemporaryDirectory() as tmp, patch("backtest.integrity.audit",
                return_value=dict(ticker="ABC",freshness=["no_stale_cue"],exclusion="stale_date")), \
                patch("builtins.print"):
            root=Path(tmp)
            backtest.replay_integrity([R],root,date(2026,1,1))
            self.assertFalse((root/"marks.json").exists())
            self.assertEqual(backtest.read(root/V/"decisions.json")["A"]["reason"],"stale_date")

    def test_query_failure_with_rows_is_not_an_empty_chain(self):
        import prices
        from io import BytesIO
        payload = b'{"rows":[],"query_execution_status":"Error"}'
        with patch("prices.urlopen",return_value=BytesIO(payload)),patch("prices.time.sleep"):
            with self.assertRaises(ValueError):
                prices.query("options","SELECT 1")

    def test_provider_gap_not_counted_as_spread(self):
        def query(db,sql):
            if db=="stocks":
                return [dict(act_symbol="ABC",date=D[n],close=100) for n in ("-1","0")]
            return []
        result=hm.load_market(EVENT,query)
        self.assertEqual(result["coverage"],"date_absent")
        self.assertEqual(result["missing_reason"]["atm"],"empty_entry_chain")
        self.assertNotIn("atm3",result)
        self.assertNotIn("quote_error",result)

    def test_bad_exit_does_not_erase_valid_marks(self):
        market={D["-1"]:{"ABC":99},D["0"]:{"ABC":100},
                "chains":{D["0"]:[Q],D["1"]:[dict(Q,bid=None)],D["3"]:[Q]}}
        m=hm.calculate(EVENT,market)
        self.assertEqual(m["missing_reason"]["atm1"],"missing_or_invalid_exit")
        self.assertIn("atm3",m)
        self.assertNotIn("atm1",m)

    def test_v2_diagnostics(self):
        marks={}
        def bad(r):
            return dict(status="observed",quote_error="ValueError",rejected_truncated_query=5000)
        backtest.resolve([R],marks,float("inf"),bad)
        self.assertEqual(marks["A"]["rejected_truncated_query"],5000)
        self.assertIn("quote_error",marks["A"])
        backtest.resolve([R],marks,float("inf"),lambda r:dict(status="observed"))
        self.assertNotIn("quote_error",marks["A"])
        self.assertNotIn("rejected_truncated_query",marks["A"])
