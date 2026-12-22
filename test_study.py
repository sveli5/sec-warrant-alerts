import unittest
from unittest.mock import patch
from datetime import datetime, timezone, timedelta, date
import catalyst_scanner as c
import study as s
import prices

D=["2026-12-21","2026-12-22","2026-12-24"]
Q="Raised guidance from $100 million to $110 million"
T=datetime.fromisoformat("2026-12-21T13:00:00+00:00")
ROW=dict(channel="earnings-guidance",headline="Revision",score=63,bias="bullish",
         evidence=Q,analysis="New forecast",risk="Unknown",event_date="")
CHAIN=dict(act_symbol="ABC",expiration="2026-12-31",call_put="Call",strike="100",bid="1.95",ask="2")
BARS={D[0]:dict(open=99,close=100),D[1]:dict(open=100,close=104)}


def fixture():
    e=c.Event("SEC","Revision","https://www.sec.gov/abc",T,"8-K")
    rec=c.analyze_record(e,[ROW],Q,"ABC",T,70)
    rec["research"]["observed"]=T.isoformat()
    db={}
    s.collect(db,{e.key:rec})
    return rec,db,db[e.key]


class Calendar:
    def date_to_session(self,day,direction):return T
    def session_open(self,s):return s+timedelta(minutes=90)
    def session_close(self,s):return s+timedelta(hours=8)
    def session_offset(self,s,n):return s+timedelta(days=n)


class Study(unittest.TestCase):
    def test_shadow(self):
        r,db,item=fixture()
        self.assertFalse(r["alerts"])
        self.assertEqual(item["rows"][0]["features"]["revision_pct"],10)
        self.assertEqual(s.schedule(item,item["rows"][0],Calendar()),D)
        self.assertIn("below cutoff",s.report(db,0))

    def test_timing(self):
        _,_,item=fixture()
        row=dict(item["rows"][0],score=90)
        self.assertEqual(s.schedule(item,row,Calendar()),"awaiting delivery")
        item["delivered"][row["channel"]]=(T+timedelta(hours=2)).isoformat()
        self.assertEqual(s.schedule(item,row,Calendar()),"intraday")

    def test_invalid_and_repeated(self):
        r,db,item=fixture()
        s.collect(db,{"0"*64:dict(r,research=dict(r["research"],observed=(T+timedelta(minutes=1)).isoformat(),
                                                   rows=[dict(ROW)]))})
        self.assertTrue(db["0"*64]["rows"][0]["features"]["repeat"])
        self.assertEqual(len(list(s.eligible(db,Calendar()))),1)
        self.assertFalse(c.validated([ROW],"fabricated",T.date(),0))

    def test_units_ranges(self):
        for q in ("guidance from $10 to $12 million","guidance from $0 to $10",
                  "guidance from $10 to $11–12","guidance from $1 billion to $25 million"):
            self.assertIsNone(s.revision(q))
        self.assertEqual(s.revision("guidance from $2.50 to $2.25"),-10)

    def test_spread_and_side(self):
        for mod in (dict(bid=0),dict(bid=1),dict(bid=3),dict(expiration=D[1]),dict(call_put="Put")):
            self.assertIsNone(s.choose([dict(CHAIN,**mod)],100,"call",D[0]))
        # A wide nearest expiration no longer blocks a later liquid one.
        self.assertEqual(s.choose([dict(CHAIN,bid=1),dict(CHAIN,strike=101)],100,"call",D[0])["strike"],101)
        self.assertIsNone(s.choose([dict(CHAIN,bid=1),dict(CHAIN,strike=101,bid=1)],100,"call",D[0]))
        # v1 keeps the old no-fallback behavior for baseline reproduction.
        self.assertIsNone(s.choose([dict(CHAIN,bid=1),dict(CHAIN,strike=101)],100,"call",D[0],
                                   version=s.LEGACY_VERSION))

    def test_spread_cap_and_recording(self):
        self.assertIsNotNone(s.choose([dict(CHAIN,bid=1.68,ask=2.0)],100,"call",D[0]))  # ~17%
        self.assertIsNotNone(s.choose([dict(CHAIN,bid=1.8,ask=2.2)],100,"call",D[0]))   # exactly 20%
        self.assertIsNone(s.choose([dict(CHAIN,bid=1.79,ask=2.2)],100,"call",D[0]))     # >20%
        self.assertIsNone(s.choose([dict(CHAIN,bid=1.68,ask=2.0)],100,"call",D[0],
                                   version=s.LEGACY_VERSION))                          # >10% under v1
        got=s.choose([dict(CHAIN,bid=1.95,ask=2)],100,"call",D[0])
        self.assertIn("spread_pct",got)
        self.assertIn("dte_bucket",got)
        self.assertEqual(got["strategy_version"],s.STRATEGY_VERSION)

    def test_malformed_quote_skipped(self):
        self.assertIsNone(s.choose([dict(CHAIN,bid=None)],100,"call",D[0]))
        self.assertEqual(s.choose([dict(CHAIN,bid=None),dict(CHAIN,strike=101)],100,"call",D[0])["strike"],101)

    def test_dte_boundaries(self):
        for n,ok in ((6,False),(7,True),(14,True),(15,True),(30,True),(45,True),(46,False)):
            exp=(date.fromisoformat(D[0])+timedelta(days=n)).isoformat()
            self.assertEqual(s.choose([dict(CHAIN,expiration=exp)],100,"call",D[0]) is not None,ok,n)

    def test_monthly_preference(self):
        weekly=(date.fromisoformat(D[0])+timedelta(days=18)).isoformat()
        standard=(date.fromisoformat(D[0])+timedelta(days=25)).isoformat()
        self.assertFalse(s.monthly(weekly))
        self.assertTrue(s.monthly(standard))
        chain=[dict(CHAIN,expiration=weekly),dict(CHAIN,expiration=standard)]
        self.assertEqual(s.choose(chain,100,"call",D[0])["expiration"],standard)
        # Bucket priority still wins over monthly preference.
        nearer=(date.fromisoformat(D[0])+timedelta(days=7)).isoformat()
        chain=[dict(CHAIN,expiration=nearer),dict(CHAIN,expiration=standard)]
        self.assertEqual(s.choose(chain,100,"call",D[0])["expiration"],nearer)

    def test_same_contract_late_prices(self):
        r=dict(ROW,features={"evidence_score":35})
        s.update(r,D,BARS,{D[0]:[CHAIN],D[1]:[dict(CHAIN,strike=101)]},1.30)
        out=r["daily"]
        self.assertNotIn("option1",out)
        self.assertEqual(out["stock1"],.04)
        s.update(r,D,{}, {D[1]:[dict(CHAIN,bid=2.50,ask=2.55)],D[2]:[dict(CHAIN,bid=0)]},0)
        self.assertEqual(out["option1"],.2435)
        self.assertEqual(out["option3"],-1.0065)

    def test_resolve(self):
        _,db,item=fixture()
        def fetch(name,symbols,day):
            if day==D[2]:raise TimeoutError()
            return [dict(BARS[day],act_symbol="ABC")] if name=="stocks" else [CHAIN]
        self.assertEqual(s.resolve(db,Calendar(),D[1],fetch),0)
        self.assertIn("option1",item["rows"][0]["daily"])
        self.assertNotIn("option3",item["rows"][0]["daily"])
        self.assertIn("All eligible",s.report(db,0))

    def test_queries(self):
        with self.assertRaises(ValueError):prices.daily("stocks",["ABC'"],D[0])
        with patch.object(prices,"query",return_value=[dict(CHAIN,date=D[1])]):
            with self.assertRaises(ValueError):prices.daily("options",["ABC"],D[0])

    def test_detection(self):
        e=c.Event("SEC","test","https://www.sec.gov/a",T,"8-K")
        self.assertIsNotNone(c.prefilter(e,"The group now expects $5 million compared with $3 million previously."))

class Comparison(unittest.TestCase):
    def test_no_future_outcomes(self):
        from comparison import compare
        history=[dict(channel="A",score=72,daily=dict(days=D,rank=40,option3=.1,resolved3="2026-12-27")) for _ in range(100)]
        today=[dict(channel=k,score=v,daily=dict(days=["2026-12-28","2026-12-29","2026-12-31"],rank=v,option3=p)) for k,v,p in (("A",70,.25),("B",90,-.1))]
        self.assertIn("Prior category returns: +25.00%",compare(history+today))
        history[0]["daily"]["resolved3"]="2026-12-29"
        self.assertIn("0/0",compare(history+today))
