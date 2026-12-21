from datetime import date,datetime,timezone,timedelta
import unittest
from unittest.mock import patch
import json
import catalyst_scanner as c
import magnitude as m
import replay as r

T=datetime(2024,6,11,20,53,tzinfo=timezone.utc)
DAY=T.date()
SALE="The Company sold 7,500,000 shares of its common stock"
FACT={"form":"10-Q","val":100_000_000,"filed":"2024-05-01","end":"2024-04-01","accn":"abc"}


def facts(*items):
    return {"dei":{"EntityCommonStockSharesOutstanding":{"units":{"shares":list(items)}}}}


def pair(i,body,weight):
    event=c.Event("SEC","test",f"https://www.sec.gov/Archives/edgar/data/{i}/a.htm",T,"8-K")
    return (event,{"prepared":{"body":body,"priority":weight,"metrics":m.extract(body)}})


class Quant(unittest.TestCase):
    def test_shares(self):
        values=m.enrich(m.extract(SALE),facts(FACT,dict(FACT,filed=str(DAY),val=1)),DAY)
        self.assertEqual(values[0]["pct"],7.5)
        self.assertIn("2024-04-01",m.context(values))
        self.assertEqual(r.signal(values),"bearish")

    def test_no_lookahead(self):
        for change in [dict(filed="2024-06-12"),dict(filed=str(DAY)),dict(val=0),
                       dict(end="2022-03-01"),dict(val="NaN")]:
            self.assertIsNone(m.baseline(facts(dict(FACT,**change)),"shares",DAY))
        self.assertIsNone(m.baseline(facts(FACT,dict(FACT,val=10)),"shares",DAY))

    def test_capacity(self):
        capacity="May sell up to a maximum amount of 75,000,000 shares of its common stock via the ATM Program."
        self.assertFalse(m.extract(capacity))
        complete="Offer and sell up to a maximum amount of 75,000,000 shares of its common stock via the ATM Program. The Company sold the maximum number of shares registered under the ATM Program."
        self.assertEqual(m.extract(complete)[0]["value"],75e6)
        self.assertFalse(m.extract("As previously disclosed, "+SALE))

    def test_guidance(self):
        v=m.extract("Updated EPS guidance from $2.00 to $1.50.")
        self.assertEqual(v[0]["pct"],-25)
        self.assertFalse(m.extract("Revenue guidance from $2 million to $1 billion"))
        self.assertFalse(m.extract("EPS guidance from $1 to $2-$3"))
        self.assertIsNone(r.signal(v+m.extract("was awarded a contract worth $80 million")))

    def test_money(self):
        data={"us-gaap":{"Assets":{"units":{"USD":[dict(FACT,val=2e9)]}},
                         "Revenues":{"units":{"USD":[dict(FACT,start="2023-01-01",end="2023-12-31",form="10-K",val=1e9),FACT]}}}}
        v=m.enrich(m.extract("We issued $300 million aggregate principal amount of senior notes. We were awarded a contract worth $50 million."),data,DAY)
        self.assertEqual(v[0]["pct"],15)
        self.assertIsNone(r.signal(v))
        v=m.enrich(m.extract("Issuer was awarded a contract worth $50 million."),data,DAY)
        self.assertEqual(v[0]["pct"],5)

    def test_selection(self):
        sale=pair(1,SALE,10)
        ordinary=pair(2,"filing",13)
        self.assertEqual(m.select([ordinary,sale],{},1),[sale])
        old={"complete":True,"research":{"issuer":"1","metrics":m.extract(SALE)}}
        self.assertEqual(m.select([sale,ordinary],{"old":old},1),[ordinary])
        batch=[pair(i,"filing",i) for i in range(20)]
        picked=m.select(batch,{},8)
        self.assertEqual(len(set(x[0].key for x in picked)),8)
        self.assertEqual(m.select(batch,{},0),[])

    def test_exhibit_only(self):
        html='<table><tr><td>10-Q</td><td><a href="/main.htm">main</a></td></tr></table>'
        with patch.object(c,"fetch",return_value=b"Exhibit sale") as fetch:
            self.assertEqual(c.filing_documents("https://www.sec.gov/a",c.Page(html),exhibits_only=True),"")
            html=html.replace("10-Q","EX-99.1")
            self.assertEqual(c.filing_documents("https://www.sec.gov/a",c.Page(html),exhibits_only=True),"Exhibit sale")
            self.assertEqual(fetch.call_count,1)

    def test_historical_filings(self):
        recent=dict(form=["10-Q","S-3"],filingDate=["2024-06-11","2024-06-11"],
                    accessionNumber=["0001326380-24-000030"],acceptanceDateTime=[T.isoformat()])
        with patch.object(c,"fetch",return_value=json.dumps(dict(filings=dict(recent=recent)))):
            rows=r.history(1326380,str(DAY),str(DAY))
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0][0],T)

    def test_missing_quotes(self):
        with patch.object(r.prices,"daily",return_value=[]):
            result=r.measure("GME",["2024-06-12","2024-06-13","2024-06-17"],"bearish")
            self.assertEqual(len(result["issues"]),6)
            self.assertNotIn("option3",result["daily"])

    def test_summary(self):
        text=r.summary([dict(side="bearish",daily={"option1":-.25}),dict(side=None)])
        self.assertIn("option | 1 | 1 | 0.0% | -25.00%",text)
        self.assertIn("option | 3 | 0 |",text)

    def test_inspection(self):
        from dataclasses import replace
        events=[replace(pair(i,"",1)[0],form="10-Q") for i in range(10)]
        events.append(pair(11,"",1)[0])
        picked=m.inspection_order(events,{str(i):["ABC"] for i in range(12)})
        self.assertLessEqual(sum(e.form=="10-Q" for e in picked),2)
        self.assertIn(events[-1],picked)
