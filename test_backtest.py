import json
from datetime import datetime,timezone,date,timedelta
import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path
import backtest as b
import cohort as c
import historical_marks as h

D={"-1":"2024-06-11","0":"2024-06-12","1":"2024-06-13","3":"2024-06-17","5":"2024-06-20"}
R=dict(acc="A",cik="100",ticker="ABC",side="bullish",days=D,shares=dict(value=10e6),sic="7371",
       accepted="2024-06-11T16:53:44-04:00",metrics=[dict(kind="guidance",value=20,new=23)])
Q=dict(strike=100,expiration="2024-06-21",call_put="Call",bid=1.95,ask=2.0)
M={D["-1"]:{"ABC":99},D["0"]:{"ABC":100,"SPY":400,"XLK":200},
   D["3"]:{"ABC":105,"SPY":404,"XLK":204},
   "chains":{D["0"]:[Q,dict(Q,strike=102)],D["3"]:[dict(Q,bid=2.5,ask=2.6)]}}


class TestData(unittest.TestCase):
    def test_index(self):
        lines=[f"10|Issuer|8-K|2024-05-01|edgar/data/10/0000000010-24-{n:06}.txt" for n in range(600)]
        lines+=["10|Issuer|8-K|2024-05-01|../../a","10|Other|10-K|2024-05-01|edgar/data/10/0000000010-24-123456.txt"]
        a=c.sample("\n".join(lines),2024,2)
        self.assertEqual(len(a),500)
        self.assertEqual(a,c.sample("\n".join(reversed(lines)),2024,2))

    def test_market(self):
        a=h.calculate(R,M)
        self.assertEqual(a["atm"]["strike"],100)
        self.assertEqual(a["otm"]["strike"],102)
        self.assertAlmostEqual(a["atm3"],.2435)
        self.assertNotIn("otm3",a)
        self.assertNotIn("atm1",a)
        self.assertAlmostEqual(a["market3"],.04)
        self.assertAlmostEqual(a["sector3"],.03)
        self.assertAlmostEqual(h.calculate(dict(R,side="bearish"),M)["market3"],-.04)

    def test_eligibility(self):
        self.assertEqual(h.calculate(dict(R,shares=dict(value=5e6)),M)["status"],"below cap")
        self.assertEqual(h.calculate(dict(R,shares=None),M)["status"],"unknown cap")
        self.assertEqual(h.calculate(R,{})["status"],"missing entry")
        self.assertIsNone(h.strategy([dict(Q,bid=1)],100,"call",D["0"],"atm"))
        self.assertIsNone(h.strategy([dict(Q,strike=110)],100,"call",D["0"],"otm"))

    def test_coverage(self):
        a=dict(R,period="discovery",reason="eligible",group="guidance bullish")
        report=b.report([a,dict(a,acc="B")],{"A":h.calculate(R,M),"B":{"status":"observed"}})
        self.assertIn("atm3 | 1/2 | 100.0% | +24.35%",report)
        self.assertIn("otm3 | 0/2 | —",report)

    def test_resumption(self):
        marks={}
        loader=lambda r:{"status":"below cap"}
        b.resolve([R],marks,float("inf"),loader)
        b.resolve([R],marks,float("inf"),lambda r:self.fail())
        self.assertEqual(marks["A"]["tries"],1)
        def fail(r):raise TimeoutError()
        marks.clear()
        for _ in range(4):b.resolve([R],marks,float("inf"),fail)
        self.assertEqual(marks["A"]["tries"],3)

    def test_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"t.json"
            b.save(p,{"a":5})
            self.assertEqual(b.read(p),{"a":5})

    def test_sessions(self):
        try:
            import exchange_calendars as xc
        except ImportError:
            self.skipTest("Real calendar tested on GitHub")
        cal=xc.get_calendar("XNYS")
        a=dict(R)
        duplicate=dict(R,acc="B")
        late=dict(R,acc="C",accepted="2024-12-31T08:00:00-05:00")
        rows=list(h.plan([a,duplicate,late],cal,"2026-01-01"))
        self.assertEqual(len(rows),1)
        self.assertEqual(a["days"],D)
        self.assertEqual(duplicate["reason"],"duplicate")
        self.assertEqual(late["reason"],"period boundary")

    def test_intraday(self):
        import intraday_replay as intra
        from types import SimpleNamespace
        day=datetime(2024,6,12,13,30,tzinfo=timezone.utc)
        cal=SimpleNamespace(session_open=lambda s: SimpleNamespace(to_pydatetime=lambda:day+timedelta(days=int(s) if isinstance(s,int) else 0)),
            session_close=lambda s:SimpleNamespace(to_pydatetime=lambda:day+timedelta(days=s,minutes=390)),
            session_offset=lambda day,i:i)
        entry=day+timedelta(minutes=15)
        quotes={entry:(100,[Q]),entry+timedelta(minutes=1):(100,[dict(Q,bid=1.3)])}
        event=dict(R,reason="eligible")
        result=intra.evaluate(event,cal,quotes)
        self.assertAlmostEqual(result["stop5"],-.3565)
        self.assertNotIn("fixed1",result)
        del quotes[entry+timedelta(minutes=1)]
        self.assertNotIn("stop1",intra.evaluate(event,cal,quotes))

    def test_intraday_entry_requires_quote(self):
        import intraday_replay as intra
        from types import SimpleNamespace
        day=datetime(2024,6,12,13,30,tzinfo=timezone.utc)
        cal=SimpleNamespace(session_open=lambda s: SimpleNamespace(to_pydatetime=lambda:day),
            session_close=lambda s: SimpleNamespace(to_pydatetime=lambda:day+timedelta(minutes=390)),
            session_offset=lambda d,i: SimpleNamespace(date=lambda: date(2024,6,12)+timedelta(days=i)))
        eod={D["0"]:(100,[Q])}
        result=intra.evaluate(dict(R,reason="eligible"),cal,{},eod=eod)
        self.assertEqual(result["status"],"no timely entry")
        self.assertEqual(result["execution_mode"],"none")
        self.assertNotIn("contract",result)

    def test_intraday_eod_never_sets_stop(self):
        import intraday_replay as intra
        from types import SimpleNamespace
        day=datetime(2024,6,12,13,30,tzinfo=timezone.utc)
        cal=SimpleNamespace(session_open=lambda s: SimpleNamespace(to_pydatetime=lambda:day),
            session_close=lambda s: SimpleNamespace(to_pydatetime=lambda:day+timedelta(minutes=390)),
            session_offset=lambda d,i: SimpleNamespace(date=lambda: date(2024,6,12)+timedelta(days=i)))
        entry=day+timedelta(minutes=15)
        eod={str(date(2024,6,12)+timedelta(days=i)):(100,[dict(Q,bid=1.0,ask=2.0)]) for i in h.HORIZONS}
        result=intra.evaluate(dict(R,reason="eligible"),cal,{entry:(100,[Q])},eod=eod)
        self.assertTrue(result["incomplete_path"])
        self.assertEqual(result["quote_source"],"mixed")
        self.assertEqual(result["quote_source_by_horizon"]["fixed1"],"eod_close")
        self.assertNotIn("stop1",result)

    def test_issuer_weighting(self):
        jobs=[dict(R,group="guidance bullish",period="validation") for i in range(40)]
        self.assertIn("validation: 1 issuers",h.diagnostics(jobs,{"A":{"status":"observed","atm3":.01}}))

    def test_directional_language(self):
        self.assertEqual(c.revision_text("Acme raises FY2024 adjusted EPS outlook")[0],"bullish")
        self.assertEqual(c.revision_text("Lowers full-year sales forecast")[0],"bearish")
        for case in ("Maintains EPS guidance", "If Acme raises full year guidance",
                     "Raises EPS guidance but cuts revenue outlook"):
            self.assertIsNone(c.revision_text(case))
