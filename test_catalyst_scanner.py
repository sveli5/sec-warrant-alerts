import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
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

if __name__ == "__main__": unittest.main()
