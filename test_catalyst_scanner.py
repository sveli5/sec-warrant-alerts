import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack
from io import BytesIO
from urllib.error import HTTPError
import catalyst_scanner as c

NOW=datetime(2026,12,15,15,tzinfo=timezone.utc)

class Tests(unittest.TestCase):
    def test_atom_and_ticker(self):
        raw=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>8-K - Example Corp</title><updated>2026-12-15T14:00:00Z</updated><link href="https://www.sec.gov/Archives/edgar/data/123/0123-index.htm"/></entry><entry><title>8-K - Fake</title><updated>2026-12-15T14:00:00Z</updated><link href="https://example.org/fake"/></entry></feed>'
        events=list(c.parse_atom(raw,"8-K"))
        self.assertEqual(len(events),1)
        self.assertEqual(c.direct_ticker(events[0],{"123":["XYZ"]}),"XYZ")
    def test_filings_includes_press_release(self):
        doc=b'<table><tr><td>8-K</td><td><a href="/Archives/edgar/data/123/doc.htm">primary</a></td></tr><tr><td>EX-99.1</td><td><a href="/Archives/edgar/data/123/exhibit.htm">release</a></td></tr></table>'
        with patch.object(c,"fetch",side_effect=[doc,b"<p>Primary filing information</p>",b"<p>Revenue guidance increases</p>"]):
            body=c.filing_documents("https://www.sec.gov/Archives/edgar/data/123/index.htm")
        self.assertIn("Revenue guidance increases",body)
    def test_validate_evidence_and_duplicates(self):
        row={"channel":"material-events","headline":"Contract","score":85,"bias":"bullish",
             "evidence":"new contract worth $50 million","analysis":"Potential revenue","risk":"Terms unknown","event_date":""}
        body="Company announced a new contract worth $50 million today."
        self.assertEqual(c.validated([row,dict(row,score=70),dict(row,evidence="fake claim in the text")],body,NOW.date()),[row])
    def test_upcoming_requires_confirmed_date(self):
        row={"channel":"upcoming-catalysts","headline":"Investor day","score":85,"bias":"neutral",
             "evidence":"Investor day is on December 20, 2026","analysis":"Watch disclosures",
             "risk":"Market expectations unknown","event_date":"2026-12-20"}
        self.assertEqual(c.validated([row],row["evidence"],NOW.date()),[row])
        self.assertFalse(c.validated([dict(row,event_date="2026-12-22")],row["evidence"],NOW.date()))
    def test_calendar(self):
        raw="BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART;TZID=America/New_York:20261217T083000\nSUMMARY:Consumer Price Index\nEND:VEVENT\nEND:VCALENDAR"
        event=list(c.calendar_events(raw,NOW))[0]
        self.assertIn("2026-12-17T08:30:00-05:00",event.text)
        self.assertTrue(c.validated([c.calendar_alert(event)],event.text,NOW.date()))
    def test_webhook_router(self):
        with patch.dict(os.environ,{"DISCORD_WEBHOOK_MATERIAL_EVENTS":"https://discord.com/api/webhooks/123/test_token"}):
            with patch.object(c,"fetch",return_value=b"") as fetch:
                c.post("material-events","Example")
                self.assertEqual(fetch.call_args.kwargs["data"]["allowed_mentions"],{"parse":[]})
        with patch.dict(os.environ,{"DISCORD_WEBHOOK_MATERIAL_EVENTS":"https://example.org/token"}):
            with self.assertRaises(RuntimeError): c.post("material-events","Example")
    def test_persist_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(c,"STATE",Path(tmp)/"state.json"):
                c.persist({"key":{"complete":True}})
                self.assertTrue(c.load_state()["key"]["complete"])
    def test_contract_exact_issuer(self):
        record={"generated_internal_id":"CONT_AWARD_123","Recipient Name":"Example, Inc.",
                "Start Date":"2026-12-15","Award Amount":25000000,"Awarding Agency":"Example agency"}
        with patch.object(c,"fetch",return_value=json.dumps({"results":[record]}).encode()):
            events=list(c.contract_events(NOW,{"exampleinc":["XYZ"]}))
            self.assertEqual(events[0].ticker_hint,"XYZ")
            self.assertIn("not necessarily announcement date",events[0].text)
    def test_dry_run_no_network_delivery(self):
        with patch.dict(os.environ,{"GEMINI_API_KEY":"mock","BLS_CALENDAR_ENABLED":"false"}), patch.object(c,"FORMS",()), patch.object(c,"RSS_FEEDS",()), patch.object(c,"ticker_maps",return_value=({},{})), patch.object(c,"contract_events",return_value=[]), patch.object(c,"regulatory_events",return_value=[]), patch.object(c,"fda_events",return_value=[]), patch.object(c,"bls_data_events",return_value=[]), patch.object(c,"post") as post:
            c.execute()
            post.assert_not_called()

    def test_fda_filter_submission_status(self):
        data={"results":[{"application_number":"NDA123456","sponsor_name":"Example", "products":[{"brand_name":"ABC"}],"submissions":[{"submission_status":"AP","submission_status_date":"20261215","submission_type":"ORIG","submission_number":"1"},{"submission_status":"AP","submission_status_date":"20250101","submission_type":"ORIG","submission_number":"2"},{"submission_status":"CR","submission_status_date":"20261215","submission_type":"ORIG","submission_number":"3"}]}]}
        with patch.object(c,"fetch",return_value=json.dumps(data).encode()):
            events=list(c.fda_events(NOW))
        self.assertEqual(len(events),1)
        self.assertIn("approved",events[0].text)

    def test_bls_updates(self):
        data={"status":"REQUEST_SUCCEEDED","Results":{"series":[{"seriesID":"LNS14000000","data":[{"year":"2026","period":"M11","periodName":"November","value":"4.2"},{"year":"2026","period":"M10","periodName":"October","value":"4.1"}]}]}}
        with patch.object(c,"fetch",return_value=json.dumps(data).encode()):
            event=list(c.bls_data_events(NOW))[0]
        self.assertTrue(c.validated([c.bls_alert(event)], event.text, NOW.date()))
        self.assertIn("+0.100",event.text)

    def test_safe_error(self):
        self.assertEqual(c.safe_error(RuntimeError("HTTP 404 from api.fda.gov")),"HTTP 404 from api.fda.gov")
        self.assertEqual(c.safe_error(RuntimeError("secret data")),"RuntimeError")

    def test_prefilter_and_excerpt_budget(self):
        event=c.Event("SEC","8-K - Example","https://www.sec.gov/Archives/edgar/data/123/a.htm",NOW,"8-K")
        self.assertIsNone(c.prefilter(event,"Annual meeting voting results and routine exhibit index."))
        body=("routine narrative "*2000)+" The company raised revenue guidance from $100 million to $150 million. "+("Appendix "*3000)
        score,excerpt=c.prefilter(event,body)
        self.assertLessEqual(len(excerpt),c.MAX_BODY_CHARS)
        self.assertIn("raised revenue guidance",excerpt)
        self.assertGreater(score,0)

    def test_pacific_day_and_afternoon_reserve(self):
        before=datetime(2026,12,15,6,0,tzinfo=c.CHICAGO)
        midday=datetime(2026,12,15,11,0,tzinfo=c.CHICAGO)
        after=datetime(2026,12,15,14,0,tzinfo=c.CHICAGO)
        self.assertEqual([c.staged_limit(t,60) for t in (before,midday,after)],[24,42,60])
        self.assertEqual(str(c.quota_day(datetime(2026,12,15,3,tzinfo=timezone.utc))),"2026-12-14")
        self.assertEqual(c.next_quota_reset(before),datetime(2026,12,16,8,tzinfo=timezone.utc))

    def test_batch_single_call_distinct_evidence_and_missing_ids(self):
        a=c.Event("SEC","Example A","https://www.sec.gov/a",NOW,"8-K")
        b=c.Event("SEC","Example B","https://www.sec.gov/b",NOW,"8-K")
        quote="Example A announced a contract worth $50 million"
        row={"channel":"material-events","headline":"Contract","score":85,"bias":"bullish","evidence":quote,"analysis":"Potential revenue","risk":"Unknown","event_date":""}
        message={"results":[{"id":a.key,"alerts":[row]},{"id":b.key,"alerts":[row]}]}
        response={"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":json.dumps(message)}]}}]}
        with patch.object(c,"fetch",return_value=json.dumps(response).encode()) as mock:
            result=c.classify_batch([(a,quote,"A"),(b,"Example B filed routine paperwork","B")],"key",NOW)
            self.assertEqual(mock.call_count,1)
            self.assertEqual(mock.call_args.kwargs["attempts"],1)
        self.assertTrue(c.validated(result[a.key],quote,NOW.date()))
        self.assertFalse(c.validated(result[b.key],"Example B filed routine paperwork",NOW.date()))
        message["results"].append({"id":a.key,"alerts":[]})
        response["candidates"][0]["content"]["parts"][0]["text"]=json.dumps(message)
        with patch.object(c,"fetch",return_value=json.dumps(response).encode()):
            self.assertNotIn(a.key,c.classify_batch([(a,quote,"A"),(b,"Example B filed routine paperwork","B")],"key",NOW))

    def test_rate_limit_no_retry(self):
        data={"error":{"details":[{"violations":[{"quotaId":"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}
        error=HTTPError("https://generativelanguage.googleapis.com/v1beta/models/example:generateContent",429,"Quota",{},BytesIO(json.dumps(data).encode()))
        with patch.object(c.urllib.request,"urlopen",side_effect=error) as request:
            with self.assertRaises(c.RateLimited) as caught:
                c.fetch("https://generativelanguage.googleapis.com/v1beta/models/example:generateContent",data={},attempts=1)
            self.assertTrue(caught.exception.daily)
            self.assertEqual(request.call_count,1)

    def test_slow_sources_reuse_cache(self):
        event=c.Event("FDA","Example","https://api.fda.gov/example",NOW,text="Approval record")
        state={}
        with patch.object(c,"persist"),patch.object(c,"fda_events",return_value=[event]) as get:
            self.assertFalse(c.source_records("FDA approvals",lambda:get(NOW),state,NOW,True)[1])
            cached,from_cache=c.source_records("FDA approvals",lambda:get(NOW),state,NOW+c.timedelta(minutes=30),True)
        self.assertTrue(from_cache)
        self.assertEqual(cached,[event])
        self.assertEqual(get.call_count,1)

    def run_streamlined(self, state, batch_side_effect, limit=8):
        now=datetime.now(timezone.utc)
        events=[c.Event("SEC",f"8-K - Company {i}",f"https://www.sec.gov/Archives/edgar/data/{i}/a.htm",now,"8-K") for i in range(1,10)]
        env={"GEMINI_API_KEY":"mock","MAX_EVENTS":"8","MAX_REQUESTS_PER_SCAN":"2","MAX_DAILY_EVALUATIONS":"60",
             "MAX_DOC_INSPECTIONS":"18","BLS_CALENDAR_ENABLED":"false"}
        env.update({c.secret_name(ch):"https://discord.com/api/webhooks/123/mock" for ch in c.CHANNELS})
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ,env))
            for name,value in [("FORMS",("8-K",)),("RSS_FEEDS",())]:stack.enter_context(patch.object(c,name,value))
            for name,value in held_sources().items():stack.enter_context(patch.object(c,name,return_value=value))
            stack.enter_context(patch.object(c,"load_state",return_value=state))
            def persist_mock(current):
                copied=json.loads(json.dumps(current));state.clear();state.update(copied)
            stack.enter_context(patch.object(c,"persist",side_effect=persist_mock))
            stack.enter_context(patch.object(c,"sec_events",return_value=events))
            stack.enter_context(patch.object(c,"filing_documents",side_effect=lambda url:"Routine meeting voting results" if "/9/" in url else "New material definitive agreement: contract awarded worth $50 million."))
            batch=stack.enter_context(patch.object(c,"classify_batch",side_effect=batch_side_effect))
            post=stack.enter_context(patch.object(c,"post"))
            c.execute(live=True,max_events=limit)
            return batch.call_count,post.call_count,events

    def test_two_batches_filter_and_deduplicate(self):
        state={}
        def answer(candidates,key,now):
            return {event.key:[{"channel":"material-events","headline":"New award","score":85,"bias":"bullish","evidence":"contract awarded worth $50 million","analysis":"Material agreement","risk":"Unknown pricing","event_date":""}] for event,body,ticker in candidates}
        batches,sent,events=self.run_streamlined(state,answer)
        self.assertEqual((batches,sent),(2,8))
        self.assertTrue(state[events[-1].key]["filtered"])
        self.assertEqual(state["gemini-budget:"+str(c.quota_day(datetime.now(timezone.utc)))]["count"],2)
        batches,sent,_=self.run_streamlined(state,answer)
        self.assertEqual((batches,sent),(0,0))

    @patch.object(c.time,"sleep")
    def test_retry_503_preserves_queue_and_budget(self,sleep):
        state={}
        batches=[]
        def classify(candidates,key,now):
            batches.append([e.key for e,_,_ in candidates])
            if len(batches)==1:
                raise RuntimeError("HTTP 503 from generativelanguage.googleapis.com")
            return {k:[] for k in batches[-1]}
        calls,sent,_=self.run_streamlined(state,classify)
        self.assertEqual((calls,sent),(2,0))
        self.assertEqual(batches[0],batches[1])
        sleep.assert_called_once_with(15)
        self.assertEqual(sum("prepared" in v for v in state.values()),4)
        self.assertEqual(next(v["count"] for k,v in state.items() if k.startswith("gemini-budget:")),2)

    @patch.object(c.time,"sleep")
    def test_repeated_503_stops(self,sleep):
        state={}
        with self.assertRaises(SystemExit):
            self.run_streamlined(state,RuntimeError("HTTP 503 from generativelanguage.googleapis.com"))
        sleep.assert_called_once_with(15)
        self.assertEqual(sum("prepared" in v for v in state.values()),8)
        self.assertEqual(next(v["count"] for k,v in state.items() if k.startswith("gemini-budget:")),2)

    @patch.object(c.time,"sleep")
    def test_no_retry_at_cap(self,sleep):
        key="gemini-budget:"+str(c.quota_day(datetime.now(timezone.utc)))
        state={key:{"seen":datetime.now(timezone.utc).isoformat(),"count":c.staged_limit(datetime.now(timezone.utc),60)-1}}
        before=state[key]["count"]
        with self.assertRaises(SystemExit):
            self.run_streamlined(state,RuntimeError("HTTP 503 from generativelanguage.googleapis.com"))
        sleep.assert_not_called()
        self.assertEqual(state[key]["count"],before+1)

    def test_cooldown_survives_next_scan(self):
        state={}
        batches,sent,_=self.run_streamlined(state,c.RateLimited(1800,False))
        self.assertEqual((batches,sent),(1,0))
        self.assertIn("gemini-cooldown",state)
        batches,sent,_=self.run_streamlined(state,lambda *args:{})
        self.assertEqual((batches,sent),(0,0))

def held_sources():
    return {"ticker_maps":({},{}),"contract_events":[],"regulatory_events":[],"fda_events":[],"bls_data_events":[]}

if __name__ == "__main__": unittest.main()

