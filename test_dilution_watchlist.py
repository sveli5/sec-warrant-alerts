import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import dilution_watchlist as w

NOW = datetime(2026, 12, 23, 13, 0, tzinfo=timezone.utc)


def add_fact(facts, tag, value, end, filed, start=None, form="10-Q", accn="a",
             taxonomy="us-gaap", unit="USD"):
    facts["facts"].setdefault(taxonomy, {}).setdefault(tag, {"units": {}})
    facts["facts"][taxonomy][tag]["units"].setdefault(unit, []).append({
        "start": start, "end": end, "val": value, "filed": filed,
        "form": form, "accn": accn,
    })


def base_facts():
    return {"facts": {"us-gaap": {}, "dei": {}}}


def filing(form, acc, day, file_number="333-100", items="",
           acceptance=None, primary="doc.htm"):
    acceptance = acceptance or f"{day}T12:00:00Z"
    return {
        "accession": acc, "form": form, "filing_date": day,
        "acceptance": acceptance, "file_number": file_number,
        "items": [x for x in items.split(",") if x],
        "primary_document": primary,
        "index_url": w.index_url_for("123", acc),
        "document_url": w.document_url_for("123", acc, primary),
        "cik": "123", "report_date": "",
    }


def fin(runway=4.0, status="estimated_negative_ocf", filed="2026-12-01", **kw):
    data = {
        "runway_months": runway, "runway_status": status,
        "as_of_filed": filed, "balance_date": "2026-09-30",
        "monthly_burn": 10_000_000.0 if status == "estimated_negative_ocf" else 0.0,
        "missing": [], "post_balance_proceeds": {"amount": 0.0, "sources": []},
        "shares_outstanding": 100_000_000.0,
    }
    data.update(kw)
    return data


def market_caps(cap=1_000_000_000.0, price=10.0, bars=None):
    shares = cap / price if price else None
    return {
        "price": price, "price_date": "2026-12-22", "volume": 1_000_000,
        "market_cap": cap, "shares_outstanding": shares,
        "bars": bars if bars is not None else [
            {"date": f"2026-12-{d:02d}", "close": price, "volume": 1_000_000}
            for d in range(1, 23)
        ],
        "stale": False,
    }


class FinancialTests(unittest.TestCase):
    def test_runway_uses_two_standalone_quarters_derived_from_ytd(self):
        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 100e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "ShortTermInvestments", 40e6, "2026-09-30", "2026-11-10")
        for end, val, filed in [
            ("2026-03-31", -30e6, "2026-05-10"),
            ("2026-06-30", -60e6, "2026-08-10"),
            ("2026-09-30", -90e6, "2026-11-10"),
        ]:
            add_fact(facts, "NetCashProvidedByUsedInOperatingActivities",
                     val, end, filed, start="2026-01-01", accn=end)
        out = w.extract_financials(facts, NOW)
        self.assertEqual(out["liquidity"], 140e6)
        self.assertEqual(out["ocf"]["quarters_used"], 2)
        self.assertEqual(out["ocf"]["method"], "two_standalone_quarters")
        self.assertEqual(out["monthly_burn"], 10e6)
        self.assertAlmostEqual(out["runway_months"], 14.0)
        self.assertEqual(out["runway_status"], "estimated_negative_ocf")
        self.assertEqual(out["missing"], [])
        self.assertEqual([q["method"] for q in out["ocf"]["quarters"]],
                         ["ytd_difference", "ytd_difference"])

    def test_alternative_ocf_tag_and_q4_derived_from_fy_minus_9m(self):
        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 60e6, "2026-12-31", "2027-02-10", form="10-K")
        # Note: filed in the future relative to NOW must be ignored.
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 50e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
                 -90e6, "2026-09-30", "2026-11-10", start="2026-01-01")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
                 -120e6, "2026-12-31", "2027-02-10", start="2026-01-01", form="10-K")
        out = w.extract_financials(facts, NOW)
        # Future 10-K facts are excluded (point-in-time discipline).
        self.assertEqual(out["balance_date"], "2026-09-30")
        self.assertEqual(out["ocf"]["quarters_used"], 0)
        self.assertEqual(out["ocf"]["method"], "period_average_fallback")
        self.assertAlmostEqual(out["runway_months"], 5.0, places=1)
        self.assertIn("NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
                      out["ocf"]["ocf_tag"])

    def test_q4_derived_from_fy_minus_9m_ytd(self):
        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 100e6, "2025-12-31", "2026-02-10", form="10-K")
        add_fact(facts, "ShortTermInvestments", 20e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivities", -90e6, "2025-09-30", "2025-11-10",
                 start="2025-01-01")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivities", -120e6, "2025-12-31", "2026-02-10",
                 start="2025-01-01", form="10-K")
        # Latest quarter pair uses Q4 (FY - 9m = -30M) and latest available Q3 fallback average.
        out = w.extract_financials(facts, NOW)
        self.assertEqual(out["ocf"]["quarters_used"], 1)
        self.assertEqual(out["ocf"]["method"], "single_standalone_quarter")
        self.assertEqual(out["ocf"]["quarters"][0]["end"], "2025-12-31")
        self.assertEqual(out["ocf"]["quarters"][0]["value"], -30e6)

    def test_balance_sheet_avoids_double_counting_and_handles_combined_tag(self):
        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 50e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "Cash", 50e6, "2026-09-30", "2026-11-10")  # duplicate alternative
        add_fact(facts, "ShortTermInvestments", 20e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "MarketableSecuritiesCurrent", 20e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
                 200e6, "2026-09-30", "2026-11-10")
        bal = w.extract_balance_sheet(facts, NOW)
        self.assertEqual(bal["liquidity"], 70e6)
        self.assertEqual(bal["cash"], 50e6)
        self.assertEqual(bal["investments"], 20e6)
        self.assertEqual(len(bal["tags"]), 2)
        self.assertEqual({t["tag"] for t in bal["tags"]},
                         {"CashAndCashEquivalentsAtCarryingValue", "ShortTermInvestments"})

        facts = base_facts()
        add_fact(facts, "CashCashEquivalentsAndShortTermInvestments", 80e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 50e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "ShortTermInvestments", 30e6, "2026-09-30", "2026-11-10")
        bal = w.extract_balance_sheet(facts, NOW)
        self.assertEqual(bal["liquidity"], 80e6)
        self.assertEqual(bal["method"], "combined_cash_and_investments_tag")

    def test_balance_sheet_amendment_latest_filed_wins(self):
        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 100e6, "2026-09-30", "2026-11-01", accn="orig")
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 80e6, "2026-09-30", "2026-11-10",
                 form="10-Q/A", accn="amend")
        bal = w.extract_balance_sheet(facts, NOW)
        self.assertEqual(bal["liquidity"], 80e6)
        self.assertEqual(bal["balance_accession"], "amend")
        self.assertEqual(bal["balance_form"], "10-Q/A")

    def test_ocf_missing_positive_and_signed_mixed_quarters(self):
        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 50e6, "2026-09-30", "2026-11-10")
        out = w.extract_financials(facts, NOW)
        self.assertEqual(out["runway_status"], "missing")
        self.assertIsNone(out["runway_months"])
        self.assertIn("operating_cash_flow", out["missing"])
        self.assertIn("runway", out["missing"])

        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 50e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivities", 10e6, "2026-06-30", "2026-08-10",
                 start="2026-04-01")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivities", 20e6, "2026-09-30", "2026-11-10",
                 start="2026-07-01")
        out = w.extract_financials(facts, NOW)
        self.assertEqual(out["runway_status"], "positive_ocf")
        self.assertEqual(out["monthly_burn"], 0.0)
        self.assertIsNone(out["runway_months"])

        # Signed average: (-40 + 10) / 2 = -15M per quarter => 5M/month,
        # never average of absolute values (which would be 8.33M/month).
        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 50e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivities", -40e6, "2026-06-30", "2026-08-10",
                 start="2026-04-01")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivities", 10e6, "2026-09-30", "2026-11-10",
                 start="2026-07-01")
        out = w.extract_financials(facts, NOW)
        self.assertEqual(out["runway_status"], "estimated_negative_ocf")
        self.assertAlmostEqual(out["monthly_burn"], 5e6)
        self.assertAlmostEqual(out["runway_months"], 10.0)

    def test_period_average_fallback_and_shares(self):
        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 120e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivities", -120e6, "2026-09-30", "2026-11-10",
                 start="2025-10-01")
        add_fact(facts, "EntityCommonStockSharesOutstanding", 50e6, "2026-11-01", "2026-11-10",
                 taxonomy="dei", unit="shares")
        out = w.extract_financials(facts, NOW)
        self.assertEqual(out["ocf"]["method"], "period_average_fallback")
        self.assertEqual(out["ocf"]["quarters_used"], 0)
        self.assertAlmostEqual(out["monthly_burn"], 120e6 / 12, delta=50_000)
        self.assertEqual(out["shares_outstanding"], 50e6)
        # Period fallback is lower confidence but still computes runway.
        self.assertIsNotNone(out["runway_months"])

    def test_post_balance_proceeds_only_reliable_and_deduplicated(self):
        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 50e6, "2026-09-30", "2026-11-01")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivities", -30e6, "2026-06-30", "2026-08-10",
                 start="2026-04-01")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivities", -30e6, "2026-09-30", "2026-11-01",
                 start="2026-07-01")
        fin_data = w.extract_financials(facts, NOW)
        self.assertAlmostEqual(fin_data["runway_months"], 5.0)
        filings = [
            filing("424B5", "acc-424", "2026-10-15", file_number="333-1"),
            filing("8-K", "acc-8k-same", "2026-10-16", file_number="333-1", items="1.01"),
            filing("8-K", "acc-8k-announced", "2026-10-20", file_number="001-x", items="1.01"),
        ]
        docs = {
            "acc-424": w.parse_document_text(
                "424B5", "We are offering shares of common stock. Gross proceeds to us are expected to be approximately $20.0 million."),
            "acc-8k-same": {"gross_proceeds": 20e6, "gross_proceeds_reliable": True,
                            "stage": "completed_or_unregistered_sale", "financing_type": "public_equity",
                            "offering_mode": "primary", "gross_proceeds_quote": "dup"},
            "acc-8k-announced": {"gross_proceeds": 30e6, "gross_proceeds_reliable": True,
                                 "stage": "announced_or_potential", "financing_type": "private_placement",
                                 "offering_mode": "primary", "gross_proceeds_quote": "announced only"},
        }
        adjusted = w.apply_post_balance_proceeds(fin_data, filings, docs, NOW, w.load_config())
        self.assertEqual(adjusted["post_balance_proceeds"]["amount"], 20e6)
        self.assertEqual(len(adjusted["post_balance_proceeds"]["sources"]), 1)
        self.assertEqual(adjusted["liquidity_before_post_balance"], 50e6)
        self.assertEqual(adjusted["liquidity_adjusted"], 70e6)
        self.assertAlmostEqual(adjusted["runway_months"], 7.0)

    def test_post_balance_ignores_up_to_or_announced_wording(self):
        doc = w.parse_document_text(
            "424B5", "We are offering shares of common stock. Gross proceeds of up to $50 million are possible.")
        self.assertIsNone(doc["gross_proceeds"])
        self.assertFalse(doc["gross_proceeds_reliable"])


class DocumentAndRegistrationTests(unittest.TestCase):
    def test_parse_document_primary_resale_atm_completed_and_debt(self):
        primary = w.parse_document_text(
            "424B5",
            "We are offering shares of our common stock. Gross proceeds of approximately $50.0 million. "
            "Maximum aggregate offering price of $100 million.")
        self.assertEqual(primary["offering_mode"], "primary")
        self.assertEqual(primary["financing_type"], "public_equity")
        self.assertEqual(primary["gross_proceeds"], 50e6)
        self.assertTrue(primary["gross_proceeds_reliable"])
        self.assertEqual(primary["shelf_capacity"], 100e6)
        self.assertTrue(primary["actual_new_shares"])
        self.assertFalse(primary["resale"])

        resale = w.parse_document_text(
            "424B3",
            "This prospectus relates to the resale of shares of common stock by the selling stockholders. "
            "We will not receive proceeds from sales by the selling stockholders.")
        self.assertEqual(resale["offering_mode"], "resale")
        self.assertTrue(resale["resale"])
        self.assertFalse(resale["actual_new_shares"])
        self.assertTrue(resale["potential_new_shares"])
        self.assertEqual(resale["financing_type"], "resale_prospectus")

        atm = w.parse_document_text(
            "8-K",
            "We entered into an at-the-market offering sales agreement under which we may sell shares of "
            "common stock from time to time.",
            filing("8-K", "a", "2026-12-01", items="1.01"))
        self.assertEqual(atm["financing_type"], "atm")
        self.assertEqual(atm["stage"], "announced_or_potential")
        self.assertTrue(atm["potential_new_shares"])
        self.assertFalse(atm["actual_new_shares"])

        completed = w.parse_document_text(
            "8-K", "We issued and sold shares of common stock to investors.",
            filing("8-K", "b", "2026-12-01", items="3.02"))
        self.assertEqual(completed["stage"], "completed_or_unregistered_sale")
        self.assertTrue(completed["actual_new_shares"])

        debt = w.parse_document_text(
            "8-K", "The company entered into a credit agreement for senior notes and a term loan.",
            filing("8-K", "c", "2026-12-01", items="1.01,2.03"))
        self.assertEqual(debt["financing_type"], "debt")
        self.assertFalse(debt["is_equity_financing"])
        self.assertTrue(debt["debt_keywords"])

    def test_debt_only_424b2_is_not_treated_as_equity_offering(self):
        doc = w.parse_document_text(
            "424B2",
            "This prospectus covers our senior notes and debt securities under an indenture.")
        self.assertEqual(doc["financing_type"], "debt")
        self.assertFalse(doc["is_equity_financing"])
        filings = [filing("424B2", "b2-debt", "2026-12-20", file_number="333-8")]
        reg = w.analyze_registrations(filings, {"b2-debt": doc}, NOW, w.load_config())
        self.assertEqual(reg["recent_offerings"], [])
        self.assertFalse(reg["already_announced"])

    def test_parse_convertible_warrant_registered_direct_and_public_equity(self):
        conv = w.parse_document_text(
            "8-K", "We entered into a securities purchase agreement for convertible notes.",
            filing("8-K", "conv", "2026-12-01", items="1.01"))
        self.assertEqual(conv["financing_type"], "convertible")
        self.assertTrue(conv["is_equity_financing"])

        warrant = w.parse_document_text(
            "8-K", "We entered into a warrant purchase agreement for the exercise of warrants.",
            filing("8-K", "war", "2026-12-01", items="1.01"))
        self.assertEqual(warrant["financing_type"], "warrant")
        self.assertTrue(warrant["potential_new_shares"])

        rd = w.parse_document_text(
            "8-K", "We agreed to a registered direct offering of shares of common stock.",
            filing("8-K", "rd", "2026-12-01", items="1.01"))
        self.assertEqual(rd["financing_type"], "registered_direct")

        pub = w.parse_document_text(
            "424B5", "We are offering shares of common stock in an underwritten public offering.")
        self.assertEqual(pub["financing_type"], "public_equity")
        self.assertEqual(pub["stage"], "priced_or_completed")
        self.assertTrue(pub["actual_new_shares"])

    def test_registration_effect_file_number_matching_and_lifecycle(self):
        filings = [
            filing("S-3", "s3-1", "2026-11-01", file_number="333-111"),
            filing("EFFECT", "eff-other", "2026-11-10", file_number="333-999"),
            filing("S-3ASR", "asr-1", "2026-12-01", file_number="333-222"),
            filing("S-1", "s1-1", "2026-12-10", file_number="333-333"),
            filing("S-3", "s3-w", "2026-12-15", file_number="333-444"),
            filing("RW", "rw-1", "2026-12-20", file_number="333-444"),
            filing("S-3", "s3-old", "2020-01-01", file_number="333-555"),
            filing("EFFECT", "eff-old", "2020-01-10", file_number="333-555"),
        ]
        reg = w.analyze_registrations(filings, {}, NOW, w.load_config())
        by_file = {r["file_number"]: r for r in reg["registrations"]}
        # Unrelated EFFECT file number must not make S-3 effective.
        self.assertEqual(by_file["333-111"]["status"], "pending")
        # S-3ASR auto-effective without an EFFECT filing.
        self.assertEqual(by_file["333-222"]["status"], "effective_auto")
        self.assertTrue(by_file["333-222"]["auto_effective"])
        # S-1 remains pending without matching EFFECT.
        self.assertEqual(by_file["333-333"]["status"], "pending")
        # RW matches by file number.
        self.assertEqual(by_file["333-444"]["status"], "withdrawn")
        # Old shelf is marked expired (estimate).
        self.assertEqual(by_file["333-555"]["status"], "expired")
        self.assertTrue(by_file["333-555"]["expired_estimate"])
        # Primary picks an active entry over withdrawn/expired.
        self.assertIn(reg["stage"], ("pending_effective", "effective_auto_s3asr"))

    def test_matching_effect_makes_registration_effective_and_amendments_update(self):
        filings = [
            filing("S-3", "s3-base", "2026-11-01", file_number="333-777"),
            filing("S-3/A", "s3-amend", "2026-11-10", file_number="333-777"),
            filing("EFFECT", "eff-777", "2026-11-20", file_number="333-777"),
        ]
        docs = {"s3-amend": {"shelf_capacity": 150e6, "shelf_capacity_quote": "up to $150 million",
                             "offering_mode": "primary"}}
        reg = w.analyze_registrations(filings, docs, NOW, w.load_config())
        r = reg["registrations"][0]
        self.assertEqual(r["status"], "effective")
        self.assertEqual(r["form"], "S-3/A")
        self.assertEqual(r["effective_date"], "2026-11-20")
        self.assertEqual(r["amendments"], ["s3-amend"])
        self.assertEqual(r["shelf_capacity"], 150e6)
        self.assertEqual(reg["stage"], "effective_shelf")

    def test_exhausted_estimate_and_priority_resale_exclusion(self):
        filings = [
            filing("S-3", "s3", "2026-01-01", file_number="333-900"),
            filing("EFFECT", "eff", "2026-01-10", file_number="333-900"),
            filing("424B5", "424", "2026-12-01", file_number="333-900"),
        ]
        docs = {
            "s3": {"shelf_capacity": 100e6, "offering_mode": "primary"},
            "424": w.parse_document_text(
                "424B5", "We are offering shares of common stock. Gross proceeds of $96.0 million."),
        }
        reg = w.analyze_registrations(filings, docs, NOW, w.load_config())
        r = reg["registrations"][0]
        self.assertEqual(r["status"], "exhausted")
        self.assertTrue(r["exhausted_estimate"])
        self.assertEqual(reg["stage"], "exhausted_estimate")
        self.assertTrue(reg["already_announced"])
        self.assertFalse(reg["recent_offerings"][0]["actual_new_shares"] is False)

    def test_debt_only_8k_excluded_from_financing_intent(self):
        filings = [
            filing("8-K", "8k-debt", "2026-12-01", file_number="001-1", items="1.01,2.03"),
            filing("8-K", "8k-eq", "2026-12-02", file_number="001-1", items="1.01"),
        ]
        docs = {
            "8k-debt": w.parse_document_text(
                "8-K", "Entered into a credit agreement for senior notes and term loan.",
                filing("8-K", "8k-debt", "2026-12-01", items="1.01,2.03")),
            "8k-eq": w.parse_document_text(
                "8-K", "Entered into an at-the-market sales agreement for shares of common stock.",
                filing("8-K", "8k-eq", "2026-12-02", items="1.01")),
        }
        reg = w.analyze_registrations(filings, docs, NOW, w.load_config())
        self.assertEqual([f["financing_type"] for f in reg["recent_8k_financings"]], ["atm"])
        self.assertTrue(reg["already_announced"])


class ScoringTests(unittest.TestCase):
    def test_scores_sum_status_bands_and_determinism(self):
        reg = {
            "registrations": [{
                "form": "S-3", "base_form": "S-3", "file_number": "333-1",
                "status": "effective", "age_days": 10,
                "effective_date": "2026-12-15", "shelf_capacity": 600e6,
                "accession": "a",
            }],
            "primary": {"status": "effective", "file_number": "333-1", "form": "S-3"},
            "recent_offerings": [], "recent_8k_financings": [],
            "stage": "effective_shelf", "already_announced": False,
        }
        market = market_caps(bars=[
            {"date": f"2026-12-{d:02d}", "close": 10 + d * 0.2, "volume": 3_000_000}
            for d in range(1, 23)
        ])
        market["bars"][-1]["volume"] = 5_000_000
        cfg = w.load_config()
        a = w.score_candidate(fin(2.0), reg, market, cfg, NOW)
        b = w.score_candidate(fin(2.0), reg, market, cfg, NOW)
        self.assertEqual(a, b)
        total = round(sum(v["points"] for v in a["components"].values()), 1)
        self.assertEqual(a["score"], total)
        self.assertEqual(a["status"], "HOT / IMMINENT")
        self.assertGreaterEqual(a["score"], 80)
        self.assertTrue(a["factors"])
        self.assertTrue(a["next_trigger"])
        self.assertEqual(a["components"]["financial_urgency"]["raw"], 30)
        self.assertEqual(a["components"]["financing_capacity"]["raw"], 25)
        self.assertEqual(a["components"]["market_conditions"]["max"], 10)
        # Status bands include all required labels.
        self.assertEqual(w.status_for_score(100, cfg), "HOT / IMMINENT")
        self.assertEqual(w.status_for_score(79.9, cfg), "WARMING UP")
        self.assertEqual(w.status_for_score(49.9, cfg), "ON RADAR")
        self.assertEqual(w.status_for_score(24.9, cfg), "LOW PRIORITY")
        self.assertEqual(w.status_for_score(50, cfg), "WARMING UP")
        self.assertEqual(w.status_for_score(25, cfg), "ON RADAR")

    def test_configurable_weights_scale_and_cap(self):
        reg = {
            "registrations": [{
                "form": "S-3", "base_form": "S-3", "file_number": "333-1",
                "status": "pending", "age_days": 5, "shelf_capacity": None,
            }],
            "primary": {"status": "pending", "file_number": "333-1", "form": "S-3"},
            "recent_offerings": [], "recent_8k_financings": [],
        }
        cfg = w.load_config({"weights": {
            "financial_urgency": 15, "financing_capacity": 25,
            "financing_intent": 50, "market_conditions": 10}})
        scored = w.score_candidate(fin(3.0), reg, market_caps(bars=[]), cfg, NOW)
        self.assertEqual(scored["components"]["financial_urgency"]["max"], 15)
        self.assertAlmostEqual(scored["components"]["financial_urgency"]["raw"], 27)
        self.assertAlmostEqual(scored["components"]["financial_urgency"]["points"], 27 * 15 / 30)
        self.assertEqual(scored["components"]["financing_intent"]["max"], 50)
        self.assertLessEqual(scored["score"], 100)

    def test_correlated_announced_signals_do_not_double_count(self):
        reg = {
            "registrations": [{
                "form": "S-3", "base_form": "S-3", "file_number": "333-1",
                "status": "effective_auto", "age_days": 2, "effective_date": "2026-12-21",
            }],
            "primary": {"status": "effective_auto", "file_number": "333-1", "form": "S-3ASR"},
            "recent_offerings": [{
                "form": "424B5", "filing_date": "2026-12-22",
                "primary_or_resale": "primary", "financing_type": "public_equity",
                "stage": "priced_or_completed",
            }],
            "recent_8k_financings": [{
                "form": "8-K", "filing_date": "2026-12-22",
                "financing_type": "atm", "stage": "announced_or_potential",
                "is_equity_financing": True,
            }],
        }
        intent = w.score_financing_intent(reg, NOW, w.load_config())
        self.assertLessEqual(intent["raw"], 35)
        self.assertEqual(intent["raw"], 35)

    def test_missing_financials_score_zero_urgency_and_missing_market_history(self):
        reg = {"registrations": [], "recent_offerings": [], "recent_8k_financings": []}
        fin_missing = fin(None, "missing", missing=["cash", "operating_cash_flow", "runway"])
        scored = w.score_candidate(fin_missing, reg, market_caps(bars=[]), w.load_config(), NOW)
        self.assertEqual(scored["components"]["financial_urgency"]["points"], 0)
        self.assertEqual(scored["components"]["market_conditions"]["points"], 0)
        self.assertIn("unavailable", scored["components"]["financial_urgency"]["factor"])


class DiscordEmbedTests(unittest.TestCase):
    def _candidate(self, idx, score=80, eligible=True):
        return {
            "cik": str(1000 + idx), "ticker": f"T{idx:02d}",
            "company": f"Company {idx}",
            "score": score, "status": w.status_for_score(score, w.load_config()),
            "runway_months": 3.5, "runway_status": "estimated_negative_ocf",
            "market": {"market_cap": 1_000_000_000.0 + idx * 1e6},
            "registration_stage": "effective_shelf",
            "registration_stage_label": "S-3 effective",
            "registration": {"stage": "effective_shelf", "primary": {
                "form": "S-3", "file_number": "333-1", "status": "effective"}},
            "recent_offerings": [], "recent_8k_financings": [],
            "already_announced": False, "predictive": True,
            "components": {
                "financial_urgency": {"points": 24, "factor": "Estimated runway 3.5 mo " + "x" * 120},
                "financing_capacity": {"points": 20, "factor": "S-3 effective shelf capacity unknown " + "y" * 120},
                "financing_intent": {"points": 30, "factor": "S-3 effective 5d"},
                "market_conditions": {"points": 5, "factor": "Market: 5d +12%, 20d +20%"},
            },
            "factors": ["a", "b", "c"],
            "next_trigger": "Next 424B5 prospectus or 8-K equity financing filing",
            "sec_links": [w.index_url_for("123", f"0000000000-26-{idx:06d}"),
                          w.edgar_company_url(123)],
            "eligibility": {"eligible": eligible, "reasons": [] if eligible else ["x"]},
        }

    def test_embed_respects_limits_and_trims_lower_priority(self):
        cands = [self._candidate(i, score=95 - i * 3) for i in range(1, 13)]
        embed = w.build_watchlist_embed(cands, NOW)
        self.assertLessEqual(len(embed["fields"]), 10)
        self.assertLessEqual(len(embed["fields"]), 25)
        self.assertLessEqual(len(embed["description"]), 4096)
        self.assertLessEqual(w._embed_char_count(embed), 6000)
        self.assertIn("1. T01", embed["fields"][0]["name"])
        self.assertIn("HOT / IMMINENT", embed["fields"][0]["name"])
        self.assertIn("PREDICTIVE", embed["fields"][0]["name"])
        value = embed["fields"][0]["value"]
        for required in ("MCap", "Runway", "Reg:", "Factors:", "Next:", "SEC:"):
            self.assertIn(required, value)
        for field in embed["fields"]:
            self.assertLessEqual(len(field["name"]), 256)
            self.assertLessEqual(len(field["value"]), 1024)
        # Sorted by score descending and never padded with ineligible candidates.
        scores = [int(f["name"].split("(")[1].split("/")[0]) for f in embed["fields"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        bad = self._candidate(99, score=99, eligible=False)
        embed2 = w.build_watchlist_embed([bad], NOW)
        self.assertEqual(embed2["fields"], [])
        self.assertIn("No eligible", embed2["description"])
        self.assertLessEqual(w._embed_char_count(embed2), 6000)

    def test_embed_with_no_candidates_is_informational_not_padding(self):
        embed = w.build_watchlist_embed([], NOW)
        self.assertEqual(embed["fields"], [])
        self.assertIn("research only", embed["description"].lower())
        self.assertIn("No eligible", embed["description"])
        self.assertLessEqual(w._embed_char_count(embed), 6000)


class OutcomeTests(unittest.TestCase):
    def snapshot(self, timestamp="2026-01-05T14:00:00Z", price=10.0,
                 price_date="2026-01-02", cap=1_000_000_000.0,
                 predictive=True):
        return {
            "snapshot_id": "2026-01-05:123",
            "timestamp": timestamp, "ticker": "TEST", "cik": "123",
            "market_cap": cap, "price": price, "price_date": price_date,
            "score": 80, "status": "HOT / IMMINENT",
            "detection_type": "predictive_preevent" if predictive else "already_announced",
            "predictive": predictive, "already_announced": not predictive,
        }

    def test_offering_within_7_days_lead_time_size_and_returns(self):
        snap = self.snapshot()
        filings = [
            # Before snapshot: must never count (no look-ahead).
            filing("424B5", "before", "2026-01-05", acceptance="2026-01-05T13:59:00Z"),
            # Same-day date-only filing has unknown intraday ordering: ignore.
            filing("424B5", "sameday", "2026-01-05", acceptance=None),
            # Debt-only 8-K is not an equity offering.
            filing("8-K", "debt", "2026-01-06", items="1.01,2.03",
                   acceptance="2026-01-06T12:00:00Z"),
            # Resale prospectus is not a new primary offering.
            filing("424B3", "resale", "2026-01-07", acceptance="2026-01-07T12:00:00Z"),
            # Qualifying primary offering 5.04 days later.
            filing("424B5", "offer", "2026-01-10", acceptance="2026-01-10T15:00:00Z",
                   file_number="333-555"),
            # Outside the 30-day window: ignored.
            filing("424B5", "late", "2026-02-20", acceptance="2026-02-20T15:00:00Z"),
        ]
        docs = {
            "before": w.parse_document_text("424B5", "We are offering shares of common stock. Gross proceeds of $100 million."),
            "sameday": w.parse_document_text("424B5", "We are offering shares of common stock. Gross proceeds of $100 million."),
            "debt": w.parse_document_text("8-K", "Credit agreement for senior notes and term loan.",
                                          filing("8-K", "debt", "2026-01-06", items="1.01,2.03")),
            "resale": w.parse_document_text("424B3", "Resale of shares by selling stockholders."),
            "offer": w.parse_document_text(
                "424B5", "We are offering shares of common stock. Gross proceeds of approximately $100.0 million."),
            "late": w.parse_document_text("424B5", "We are offering shares of common stock."),
        }
        bars = [
            {"date": "2026-01-05", "close": 11.0, "volume": 1000},
            {"date": "2026-01-06", "close": 12.0, "volume": 1000},
            {"date": "2026-01-07", "close": 13.0, "volume": 1000},
            {"date": "2026-01-08", "close": 14.0, "volume": 1000},
            {"date": "2026-01-09", "close": 15.0, "volume": 1000},
        ]
        fetcher = lambda symbol, price_date, count, now: (bars, None)
        out = w.resolve_snapshot_outcome(
            snap, filings, docs, datetime(2026, 1, 11, tzinfo=timezone.utc),
            w.load_config(), price_fetcher=fetcher,
            submissions_fetched_at="2026-01-11T00:00:00Z")
        self.assertTrue(out["offering_announced"])
        self.assertTrue(out["announced_within_7d"])
        self.assertTrue(out["announced_within_14d"])
        self.assertTrue(out["announced_within_30d"])
        self.assertEqual(out["first_offering"]["accession"], "offer")
        self.assertAlmostEqual(out["lead_time_days"], (5 * 24 + 1) / 24, places=2)
        self.assertEqual(out["financing_type"], "public_equity")
        self.assertEqual(out["offering_size"], 100e6)
        self.assertEqual(out["size_to_market_cap"], 0.1)
        self.assertEqual(out["stock_returns"]["1d"], 0.1)
        self.assertEqual(out["stock_returns"]["3d"], 0.3)
        self.assertEqual(out["stock_returns"]["5d"], 0.5)
        self.assertTrue(out["decision_final"])
        self.assertEqual(out["returns_status"], "complete")
        self.assertEqual(out["detection_type"], "predictive_preevent")
        self.assertIn("not a trading expectancy claim", out["caveat"])

    def test_no_offering_not_final_until_window_elapsed_with_fresh_submissions(self):
        snap = self.snapshot()
        filings = [filing("S-3", "reg", "2026-01-10", acceptance="2026-01-10T12:00:00Z")]
        before = w.resolve_snapshot_outcome(
            snap, filings, {}, datetime(2026, 1, 20, tzinfo=timezone.utc),
            w.load_config(), price_fetcher=lambda *a: ([], None),
            submissions_fetched_at="2026-01-20T00:00:00Z")
        self.assertFalse(before["offering_announced"])
        self.assertFalse(before["decision_final"])
        self.assertEqual(before["status"], "pending")
        # After 30 days but submissions were last fetched before window end.
        stale = w.resolve_snapshot_outcome(
            snap, filings, {}, datetime(2026, 2, 10, tzinfo=timezone.utc),
            w.load_config(), price_fetcher=lambda *a: ([], None),
            submissions_fetched_at="2026-01-20T00:00:00Z")
        self.assertFalse(stale["decision_final"])
        # Fresh submissions after window end allow final no-offering decision.
        final = w.resolve_snapshot_outcome(
            snap, filings, {}, datetime(2026, 2, 10, tzinfo=timezone.utc),
            w.load_config(), price_fetcher=lambda *a: ([], None),
            submissions_fetched_at="2026-02-10T00:00:00Z")
        self.assertTrue(final["decision_final"])
        self.assertFalse(final["offering_announced"])
        self.assertTrue(final["resolved"])

    def test_8k_3_02_and_missing_returns_and_announced_flag(self):
        snap = self.snapshot(predictive=False)
        filings = [filing("8-K", "unreg", "2026-01-09", items="3.02",
                          acceptance="2026-01-09T12:00:00Z")]
        docs = {"unreg": w.parse_document_text(
            "8-K", "We issued and sold shares of common stock in a private placement.",
            filing("8-K", "unreg", "2026-01-09", items="3.02"))}
        out = w.resolve_snapshot_outcome(
            snap, filings, docs, datetime(2026, 1, 10, tzinfo=timezone.utc),
            w.load_config(), price_fetcher=lambda *a: ([], "market_fetch_ValueError"))
        self.assertTrue(out["offering_announced"])
        self.assertTrue(out["announced_within_7d"])
        self.assertEqual(out["detection_type"], "already_announced")
        self.assertFalse(out["predictive"])
        self.assertEqual(out["stock_returns"], {"1d": None, "3d": None, "5d": None})
        self.assertEqual(out["returns_status"], "missing")
        self.assertIn("market_fetch_failed", out["missing_reasons"])
        self.assertIn("offering_size_unknown", out["missing_reasons"])

    def test_stale_price_date_does_not_include_pre_snapshot_bars(self):
        # Snapshot is Jan 5 premarket but recorded price is stale (Jan 2).
        # Bars dated Jan 5 after the snapshot session close are forward; a
        # hypothetical pre-snapshot bar or same-day after-close snapshot must not
        # be counted.
        snap = self.snapshot(timestamp="2026-01-05T14:00:00Z",
                             price_date="2026-01-02")
        bars = [
            {"date": "2026-01-02", "close": 9.0, "volume": 1},
            {"date": "2026-01-05", "close": 11.0, "volume": 1},
            {"date": "2026-01-06", "close": 12.0, "volume": 1},
        ]
        out = w.resolve_snapshot_outcome(
            snap, [], {}, NOW, w.load_config(),
            price_fetcher=lambda *a: (bars, None))
        self.assertEqual(out["stock_returns"]["1d"], 0.1)
        self.assertIsNone(out["stock_returns"]["3d"])
        self.assertEqual(out["returns_status"], "partial")
        # Snapshot after the Jan 5 close: Jan 5 close is not forward.
        late = self.snapshot(timestamp="2026-01-05T22:00:00Z",
                             price_date="2026-01-02")
        out2 = w.resolve_snapshot_outcome(
            late, [], {}, NOW, w.load_config(),
            price_fetcher=lambda *a: (bars, None))
        self.assertEqual(out2["stock_returns"]["1d"], 0.2)
        self.assertEqual(out2["stock_return_details"]["1d"]["date"], "2026-01-06")

    def test_same_day_price_returns_start_strictly_after_price_date(self):
        snap = self.snapshot(price_date="2026-01-02")
        bars = [
            {"date": "2026-01-02", "close": 99.0, "volume": 1},  # same date, must not count
            {"date": "2026-01-05", "close": 11.0, "volume": 1},
            {"date": "2026-01-06", "close": 12.0, "volume": 1},
        ]
        calls = {}

        def fetcher(symbol, price_date, count, now):
            calls["price_date"] = price_date
            return bars[1:], None

        out = w.resolve_snapshot_outcome(snap, [], {}, NOW, w.load_config(), price_fetcher=fetcher)
        self.assertEqual(calls["price_date"], "2026-01-02")
        self.assertEqual(out["stock_returns"]["1d"], 0.1)
        self.assertEqual(out["stock_returns"]["3d"], None)
        self.assertEqual(out["returns_status"], "partial")


class OutcomeResolverTests(unittest.TestCase):
    def test_fresh_snapshots_are_skipped_without_price_queries(self):
        store = w.empty_store()
        store["snapshots"]["2026-12-23:123"] = {
            "snapshot_id": "2026-12-23:123", "timestamp": w.iso(NOW),
            "ticker": "TEST", "cik": "123", "price": 10.0,
            "price_date": "2026-12-22", "outcome": None,
        }
        with patch.object(w, "fetch_bars_range",
                          side_effect=AssertionError("should not query")):
            out = w.resolve_outcomes(store, NOW + timedelta(hours=1), w.load_config())
        self.assertEqual(out["processed"], 0)

    def test_pending_outcomes_batch_price_history_and_resolve(self):
        store = w.empty_store()
        snap_ts = "2026-01-05T14:00:00Z"
        for cik, ticker in (("123", "AAA"), ("456", "BBB")):
            store["snapshots"][f"2026-01-05:{cik}"] = {
                "snapshot_id": f"2026-01-05:{cik}", "timestamp": snap_ts,
                "ticker": ticker, "cik": cik, "price": 10.0,
                "price_date": "2026-01-02", "market_cap": 1e9,
                "detection_type": "predictive_preevent",
                "predictive": True, "already_announced": False, "outcome": None,
            }
            store["submissions_cache"][cik] = {
                "fetched_at": "2026-02-10T00:00:00Z", "data": {"filings": []}}
        bars = {
            "AAA": [{"date": f"2026-01-0{d}", "close": 10 + d, "volume": 100}
                    for d in (5, 6, 7, 8, 9)],
            "BBB": [{"date": f"2026-01-0{d}", "close": 20 + d, "volume": 100}
                    for d in (5, 6, 7, 8, 9)],
        }
        calls = {}

        def fake_batch(symbols, start, end, chunk_size=20):
            calls["symbols"] = symbols
            calls["start"] = start
            calls["end"] = end
            return bars, []

        with patch.object(w, "fetch_bars_range", side_effect=fake_batch):
            out = w.resolve_outcomes(store, datetime(2026, 2, 10, tzinfo=timezone.utc),
                                     w.load_config())
        self.assertEqual(out["processed"], 2)
        self.assertEqual(calls["symbols"], ["AAA", "BBB"])
        self.assertEqual(calls["start"], w.parse_day("2026-01-05"))
        aaa = store["snapshots"]["2026-01-05:123"]["outcome"]
        bbb = store["snapshots"]["2026-01-05:456"]["outcome"]
        self.assertEqual(aaa["stock_returns"]["1d"], round(15 / 10 - 1, 6))
        self.assertEqual(bbb["stock_returns"]["5d"], round(29 / 10 - 1, 6))
        self.assertEqual(aaa["returns_status"], "complete")
        self.assertTrue(aaa["decision_final"])
        self.assertFalse(aaa["offering_announced"])


class StoreAndIncrementalTests(unittest.TestCase):
    def test_store_atomic_corrupt_recovery_and_snapshot_idempotence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "store.json"
            store = w.empty_store()
            store["candidates"]["123"] = {"cik": "123", "ticker": "ABC"}
            w.save_store(store, path)
            loaded = w.load_store(path)
            self.assertEqual(loaded["candidates"]["123"]["ticker"], "ABC")
            # Real SEC/XBRL records can carry date objects; storage must not
            # crash on them.
            store["facts_cache"]["123"] = {
                "fetched_at": w.iso(NOW),
                "financials": {"shares_source": {"end": NOW.date()}},
            }
            w.save_store(store, path)
            self.assertEqual(w.load_store(path)["facts_cache"]["123"]
                             ["financials"]["shares_source"]["end"], "2026-12-23")
            path.write_text("{not valid json")
            self.assertEqual(w.load_store(path)["candidates"], {})
            store = w.empty_store()
            cand = {
                "cik": "123", "ticker": "ABC", "company": "ABC Inc",
                "score": 70, "status": "WARMING UP", "components": {},
                "market": {"market_cap": 1e9, "price": 10, "price_date": "2026-12-22",
                           "shares_outstanding": 1e8},
                "runway_months": 4, "runway_status": "estimated_negative_ocf",
                "registration_stage": "effective_shelf",
                "registration": {"stage": "effective_shelf", "primary": {},
                                 "registrations": []},
                "filing_ids": ["a"], "filings": [], "factors": [],
                "eligibility_reasons": [], "eligibility": {"eligible": True},
                "next_trigger": "next", "freshness": {}, "missing": [],
                "uncertainties": [], "already_announced": False,
                "predictive": True, "detection_type": "predictive_preevent",
                "sec_links": [],
            }
            s1 = w.make_snapshot(cand, NOW, store)
            s2 = w.make_snapshot(dict(cand, score=95), NOW, store)
            self.assertEqual(s1["snapshot_id"], s2["snapshot_id"])
            self.assertEqual(s2["score"], 70)  # point-in-time snapshot immutable
            self.assertEqual(len(store["snapshots"]), 1)
            s3 = w.make_snapshot(cand, NOW + timedelta(days=1), store)
            self.assertNotEqual(s1["snapshot_id"], s3["snapshot_id"])
            for key in ("ticker", "cik", "market_cap", "price", "score", "components",
                        "runway_months", "registration_stage", "filing_ids", "factors",
                        "freshness", "missing"):
                self.assertIn(key, s1)

    def test_submissions_cache_and_financials_refresh_on_new_report(self):
        raw_sub = {
            "cik": "123", "name": "Example Inc", "tickers": ["EXMP"],
            "exchanges": ["Nasdaq"],
            "filings": {"recent": {
                "accessionNumber": ["0000000000-26-000001"],
                "filingDate": ["2026-12-01"],
                "acceptanceDateTime": ["2026-12-01T12:00:00Z"],
                "form": ["S-3"], "fileNumber": ["333-1"], "items": [""],
                "primaryDocument": ["doc.htm"], "reportDate": [""],
            }},
        }
        facts = base_facts()
        add_fact(facts, "CashAndCashEquivalentsAtCarryingValue", 50e6, "2026-09-30", "2026-11-10")
        add_fact(facts, "NetCashProvidedByUsedInOperatingActivities", -30e6, "2026-09-30", "2026-11-10",
                 start="2026-07-01")
        calls = {"fetch": 0}

        def fake_fetch(url, **kwargs):
            calls["fetch"] += 1
            return raw_sub if "submissions" in url else facts

        with patch.object(w, "fetch_json", side_effect=fake_fetch):
            store = w.empty_store()
            data, cached = w.get_submissions("123", store, NOW, w.load_config())
            self.assertFalse(cached)
            self.assertEqual(calls["fetch"], 1)
            _, cached = w.get_submissions("123", store, NOW + timedelta(hours=1), w.load_config())
            self.assertTrue(cached)
            self.assertEqual(calls["fetch"], 1)
            w.get_submissions("123", store, NOW + timedelta(hours=13), w.load_config())
            self.assertEqual(calls["fetch"], 2)

        cfg = w.load_config()
        store = w.empty_store()
        submissions_old = w.trim_submissions(raw_sub)
        with patch.object(w, "fetch_json", return_value=facts) as fetch:
            f1, cached = w.get_financials("123", store, NOW, cfg, submissions_old)
            self.assertFalse(cached)
            self.assertEqual(fetch.call_count, 1)
            f2, cached = w.get_financials("123", store, NOW + timedelta(hours=2), cfg, submissions_old)
            self.assertTrue(cached)
            self.assertEqual(fetch.call_count, 1)
            new_sub = json.loads(json.dumps(submissions_old))
            new_sub["filings"].insert(0, {
                "accessionNumber": "0000000000-26-000002", "filingDate": "2026-12-23",
                "acceptanceDateTime": "2026-12-23T14:00:00Z", "form": "10-Q",
                "fileNumber": "", "items": "", "primaryDocument": "q.htm", "reportDate": "",
            })
            self.assertTrue(w.financials_need_fetch("123", store, NOW + timedelta(hours=2), cfg, new_sub))
            f3, cached = w.get_financials("123", store, NOW + timedelta(hours=2), cfg, new_sub)
            self.assertFalse(cached)
            self.assertEqual(fetch.call_count, 2)

    def test_discover_from_feeds_extracts_cik_and_filters_old_or_bad(self):
        event_ok = types.SimpleNamespace(
            title="S-3 - Example Corp (0000000123) (Filer)",
            url="https://www.sec.gov/Archives/edgar/data/123/000000000026000001/0000000000-26-000001-index.htm",
            published=NOW - timedelta(hours=2), form="S-3", source="SEC")
        event_old = types.SimpleNamespace(
            title="S-3 - Old Corp (0000000456) (Filer)",
            url="https://www.sec.gov/Archives/edgar/data/456/000000000026000002/0000000000-26-000002-index.htm",
            published=NOW - timedelta(days=10), form="S-3", source="SEC")
        event_bad = types.SimpleNamespace(
            title="S-3 - Foreign", url="https://example.org/x", published=NOW,
            form="S-3", source="SEC")
        stats = {}

        def fake_sec_events(form):
            if form == "S-3":
                return [event_ok, event_old, event_bad]
            if form == "8-K":
                raise RuntimeError("HTTP 500")
            return []

        with patch.object(w.c, "sec_events", side_effect=fake_sec_events):
            found = w.discover_from_feeds(w.empty_store(), NOW, w.load_config(), stats)
        self.assertIn("123", found)
        self.assertNotIn("456", found)
        self.assertEqual(found["123"]["feed_forms"], ["S-3"])
        self.assertTrue(any("8-K" in e for e in stats["feed_errors"]))

    def test_run_watchlist_end_to_end_incremental_and_missing_retention(self):
        feed = {
            "123": {"feed_forms": ["S-3"], "events": []},
            "456": {"feed_forms": ["S-3"], "events": []},
            "789": {"feed_forms": ["S-3"], "events": []},
        }
        submissions = {}
        for cik, ticker in (("123", "TEST"), ("456", "MISS"), ("789", "SMALL")):
            submissions[cik] = {
                "cik": cik, "name": f"{ticker} Inc", "tickers": [ticker],
                "exchanges": ["Nasdaq"], "sic": "Silicon", "sicDescription": "Tech",
                "fiscalYearEnd": "1231", "filings": [{
                    "accessionNumber": f"0000000000-26-00000{cik[-1]}",
                    "filingDate": "2026-12-20",
                    "acceptanceDateTime": "2026-12-20T12:00:00Z",
                    "form": "S-3", "fileNumber": f"333-{cik}",
                    "items": "", "primaryDocument": "doc.htm", "reportDate": "",
                }],
            }
        shares = {"123": 100e6, "456": 100e6, "789": 10e6}
        good_fin = fin(3.0, "estimated_negative_ocf")
        missing_fin = {
            "balance": {"liquidity": None, "balance_date": None, "missing": ["cash"], "notes": []},
            "ocf": {"ocf_status": "missing", "monthly_burn": None,
                    "missing": ["operating_cash_flow"], "notes": []},
            "liquidity": None, "monthly_burn": None, "runway_months": None,
            "runway_status": "missing", "runway_method": None,
            "missing": ["cash", "operating_cash_flow", "runway"],
            "shares_outstanding": 100e6, "shares_source": {"tag": "dei"},
            "as_of_filed": None, "balance_date": None,
        }
        bars = [{"date": f"2026-12-{d:02d}", "close": 10 + d * 0.2,
                 "volume": 2_000_000} for d in range(1, 23)]

        def fake_doc(cik, f, store, now, cfg, budget=None):
            return {
                "accession": f["accession"], "form": f["form"], "error": None,
                "shelf_capacity": 100e6, "shelf_capacity_quote": "up to $100 million",
                "offering_mode": "primary", "financing_type": "shelf_registration",
                "stage": "registered_potential", "equity_keyword": True,
                "is_equity_financing": True, "debt_keywords": [],
                "gross_proceeds": None, "gross_proceeds_reliable": False,
            }

        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "watch.json"
            with patch.object(w, "discover_from_feeds", return_value=feed), \
                    patch.object(w, "get_submissions",
                                 side_effect=lambda cik, *a, **k: (json.loads(json.dumps(submissions[str(cik)])), False)), \
                    patch.object(w, "get_shares_from_concept", side_effect=lambda cik, *a, **k: shares.get(str(cik))), \
                    patch.object(w, "fetch_latest_market",
                                 side_effect=lambda syms, *a, **k: ({
                                     s: {"close": 10.0, "date": "2026-12-22",
                                         "volume": 3_000_000, "stale": False}
                                     for s in syms
                                 }, [])), \
                    patch.object(w, "get_financials",
                                 side_effect=lambda cik, *a, **k: (
                                     json.loads(json.dumps(good_fin if str(cik) == "123" else missing_fin)), False)), \
                    patch.object(w, "get_doc_analysis", side_effect=fake_doc), \
                    patch.object(w, "fetch_price_history",
                                 side_effect=lambda syms, *a, **k: ({s: bars for s in syms}, [])):
                result = w.run_watchlist(now=NOW, store_path=store_path)
                first = w.load_store(store_path)
                self.assertEqual([c["ticker"] for c in result["candidates"]], ["TEST"])
                self.assertGreaterEqual(result["candidates"][0]["score"], 25)
                self.assertTrue(result["candidates"][0]["eligibility"]["eligible"])
                # Incomplete candidate retained, not displayed, not permanently dropped.
                self.assertIn("456", first["candidates"])
                miss = first["candidates"]["456"]
                self.assertTrue(miss["incomplete"])
                self.assertFalse(miss["eligibility"]["eligible"])
                self.assertIn("runway_unavailable", miss["eligibility_reasons"])
                self.assertIn("cash", miss["missing"])
                # Below market-cap candidate is excluded from stored watchlist.
                self.assertNotIn("789", first["candidates"])
                self.assertEqual(len(first["snapshots"]), 2)
                self.assertIn("123", [k.split(":")[1] for k in first["snapshots"]])
                snap = first["snapshots"]["2026-12-23:123"]
                for key in ("ticker", "cik", "market_cap", "price", "score", "components",
                            "runway_months", "registration_stage", "filing_ids",
                            "factors", "freshness", "missing", "outcome"):
                    self.assertIn(key, snap)
                # Same-day rerun does not duplicate snapshots or candidates.
                result2 = w.run_watchlist(now=NOW + timedelta(hours=1), store_path=store_path)
                second = w.load_store(store_path)
                self.assertEqual(len(second["snapshots"]), 2)
                self.assertEqual([c["ticker"] for c in result2["candidates"]], ["TEST"])
                self.assertEqual(len(result2["payload"]["embeds"]), 1)
                self.assertLessEqual(w._embed_char_count(result2["payload"]["embeds"][0]), 6000)
                # Export research writes snapshots/outcomes/metadata.
                meta = w.export_research(second, Path(tmp) / "export")
                self.assertEqual(meta["snapshot_count"], 2)
                self.assertTrue((Path(tmp) / "export" / "snapshots.json").exists())
                self.assertTrue((Path(tmp) / "export" / "outcomes.json").exists())

    def test_run_watchlist_survives_market_failure_and_persists_incomplete(self):
        feed = {"123": {"feed_forms": ["S-3"], "events": []}}
        sub = {
            "cik": "123", "name": "TEST Inc", "tickers": ["TEST"], "exchanges": ["Nasdaq"],
            "sic": "", "sicDescription": "", "fiscalYearEnd": "1231",
            "filings": [{
                "accessionNumber": "0000000000-26-000001", "filingDate": "2026-12-20",
                "acceptanceDateTime": "2026-12-20T12:00:00Z", "form": "S-3",
                "fileNumber": "333-123", "items": "", "primaryDocument": "doc.htm",
                "reportDate": "",
            }],
        }
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "watch.json"
            with patch.object(w, "discover_from_feeds", return_value=feed), \
                    patch.object(w, "get_submissions", return_value=(sub, False)), \
                    patch.object(w, "get_shares_from_concept", return_value=None), \
                    patch.object(w, "fetch_latest_market", side_effect=RuntimeError("provider down")), \
                    patch.object(w, "get_financials", return_value=(w._placeholder_financials(), False)), \
                    patch.object(w, "get_doc_analysis", return_value={"error": "NetworkError"}), \
                    patch.object(w, "fetch_price_history", side_effect=RuntimeError("provider down")):
                result = w.run_watchlist(now=NOW, store_path=store_path)
                self.assertEqual(result["candidates"], [])
                self.assertTrue(result["stats"]["market_errors"])
                stored = w.load_store(store_path)["candidates"]
                self.assertIn("123", stored)
                self.assertFalse(stored["123"]["eligibility"]["eligible"])
                self.assertIn("market_cap", stored["123"]["missing"])


class AdditionalGuardrailTests(unittest.TestCase):
    def test_resale_only_is_separate_from_already_announced_primary_offering(self):
        filings = [filing("424B3", "resale", "2026-12-20", file_number="333-9")]
        docs = {
            "resale": w.parse_document_text(
                "424B3",
                "This prospectus relates to the resale of shares of common stock "
                "by the selling stockholders."),
        }
        reg = w.analyze_registrations(filings, docs, NOW, w.load_config())
        self.assertTrue(reg["resale_only"])
        self.assertFalse(reg["already_announced"])
        self.assertEqual(reg["recent_offerings"][0]["primary_or_resale"], "resale")
        # A primary 424B5 is already announced.
        filings2 = [filing("424B5", "primary", "2026-12-20", file_number="333-10")]
        docs2 = {
            "primary": w.parse_document_text(
                "424B5", "We are offering shares of common stock. Gross proceeds of $50 million."),
        }
        reg2 = w.analyze_registrations(filings2, docs2, NOW, w.load_config())
        self.assertFalse(reg2["resale_only"])
        self.assertTrue(reg2["already_announced"])

    def test_superseded_pending_registration_and_amendment_accessions(self):
        filings = [
            filing("S-3", "old-base", "2026-11-01", file_number="333-111"),
            filing("S-3", "new-base", "2026-12-01", file_number="333-222"),
            filing("S-3/A", "new-amend", "2026-12-05", file_number="333-222"),
            filing("EFFECT", "new-eff", "2026-12-10", file_number="333-222"),
        ]
        reg = w.analyze_registrations(filings, {}, NOW, w.load_config())
        by_file = {r["file_number"]: r for r in reg["registrations"]}
        self.assertEqual(by_file["333-111"]["status"], "superseded_estimate")
        self.assertTrue(by_file["333-111"]["superseded_estimate"])
        self.assertEqual(by_file["333-222"]["status"], "effective")
        self.assertEqual(by_file["333-222"]["superseded_accessions"],
                         ["new-base"])
        self.assertEqual(reg["stage"], "effective_shelf")

    def test_date_only_same_day_filing_is_not_lookahead(self):
        sub = {"filings": [{
            "accessionNumber": "0000000000-26-000099", "filingDate": "2026-12-23",
            "acceptanceDateTime": "", "form": "424B5", "fileNumber": "333-9",
            "items": "", "primaryDocument": "doc.htm", "reportDate": "",
        }]}
        rec = w.filing_records(sub, "123")[0]
        self.assertTrue(rec["acceptance_estimated"])
        self.assertFalse(w._filing_available(rec, NOW))
        self.assertTrue(w._filing_available(rec, NOW + timedelta(days=1)))
        self.assertIsNone(w._strict_event_ts(rec, NOW))
        later = w._strict_event_ts(rec, NOW - timedelta(days=1))
        self.assertIsNotNone(later)

    def test_exact_date_batches_and_sparse_history_cache(self):
        calls = []

        def fake_query(db, sql):
            calls.append(sql)
            return [
                {"act_symbol": "MESO", "date": "2026-12-15", "close": "10.00", "volume": "50"},
                {"act_symbol": "MESO", "date": "2026-12-22", "close": "11.00", "volume": "100"},
            ]

        with patch.object(w.prices, "query", side_effect=fake_query):
            bars, errors = w.fetch_bars_range(
                ["MESO"], date(2026, 12, 14), date(2026, 12, 22))
        self.assertEqual(errors, [])
        self.assertIn("date IN", calls[0])
        self.assertNotIn("date >=", calls[0])
        self.assertEqual(len(bars["MESO"]), 2)

        with patch.object(w.prices, "query", side_effect=ValueError("provider timeout")):
            bars, errors = w.fetch_bars_range(
                ["MESO"], date(2026, 12, 14), date(2026, 12, 22))
        self.assertEqual(bars["MESO"], [])
        self.assertTrue(errors)

        store = w.empty_store()
        seen_dates = {}

        def fake_exact(symbols, dates, chunk_size=20, date_batch_size=12):
            seen_dates["dates"] = list(dates)
            return {"MESO": [
                {"date": "2026-11-24", "close": 9.0, "volume": 40},
                {"date": "2026-12-15", "close": 10.0, "volume": 50},
                {"date": "2026-12-21", "close": 10.5, "volume": 70},
                {"date": "2026-12-22", "close": 11.0, "volume": 100},
            ]}, []

        with patch.object(w, "_fetch_exact_dates", side_effect=fake_exact) as fetch:
            histories, errors = w.fetch_price_history(
                ["MESO"], store, NOW, w.load_config())
            self.assertEqual(errors, [])
            self.assertTrue(histories["MESO"])
            self.assertLessEqual(len(seen_dates["dates"]), 7)
            self.assertEqual(fetch.call_count, 1)
            # Same market day reuses the persistent cache.
            histories2, _ = w.fetch_price_history(
                ["MESO"], store, NOW, w.load_config())
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(histories2["MESO"], histories["MESO"])
        scored = w.score_market_conditions({"market_cap": 1e9, "bars": histories["MESO"]},
                                           w.load_config())
        self.assertGreater(scored["points"], 0)

    def test_candidate_requires_equity_registration_or_financing_evidence(self):
        cfg = w.load_config()
        registration = {
            "registrations": [], "primary": None, "stage": "none",
            "stage_label": "No active registration", "recent_offerings": [],
            "recent_8k_financings": [], "active_statuses": [],
            "already_announced": False,
        }
        market = {
            "price": 10.0, "price_date": "2026-12-22", "volume": 3_000_000,
            "bars": [
                {"date": "2026-11-24", "close": 8.0, "volume": 1_000_000},
                {"date": "2026-12-15", "close": 9.0, "volume": 2_000_000},
                {"date": "2026-12-22", "close": 10.0, "volume": 3_000_000},
            ],
        }
        cand = w.build_candidate(
            "123", {"name": "Test Inc"}, "TEST", [], {}, fin(2.0), registration,
            market, NOW, cfg)
        self.assertGreaterEqual(cand["score"], 25)
        self.assertFalse(cand["eligibility"]["eligible"])
        self.assertIn("no_equity_registration_or_financing_evidence",
                      cand["eligibility_reasons"])
        embed = w.build_watchlist_embed([cand], NOW, cfg)
        self.assertEqual(embed["fields"], [])

    def test_backlog_is_bounded_and_rotation_tries_deferred_profiles(self):
        feed = {
            "102": {"feed_forms": ["S-3"], "events": []},
            "104": {"feed_forms": ["S-3"], "events": []},
            "101": {"feed_forms": ["8-K"], "events": []},
            "103": {"feed_forms": ["8-K"], "events": []},
        }
        selected = []

        def failing_submissions(cik, *a, **k):
            selected.append(str(cik))
            raise RuntimeError("temporary network error")

        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "watch.json"
            with patch.object(w, "discover_from_feeds", return_value=feed), \
                    patch.object(w, "get_submissions", side_effect=failing_submissions):
                r1 = w.run_watchlist(
                    now=NOW, store_path=store_path,
                    config={"max_profiles_per_run": 1,
                            "max_consecutive_submission_errors": 5})
                self.assertEqual(r1["stats"]["profiles_selected"], 1)
                self.assertEqual(r1["stats"]["profiles_deferred"], 3)
                self.assertEqual(selected, ["102"])
                # Next run with no new feed work still promotes deferred backlog.
                r2 = w.run_watchlist(
                    now=NOW + timedelta(hours=1), store_path=store_path,
                    config={"max_profiles_per_run": 1,
                            "max_consecutive_submission_errors": 5})
                self.assertEqual(r2["stats"]["profiles_selected"], 1)
                self.assertEqual(selected, ["102", "104"])
                stored = w.load_store(store_path)
                self.assertEqual(set(stored["discovery_backlog"]),
                                 {"101", "102", "103", "104"})
                self.assertEqual(stored["discovery_backlog"]["102"]["attempts"], 1)
                self.assertEqual(stored["discovery_backlog"]["104"]["attempts"], 1)
                self.assertNotIn("101", selected)

    def test_cli_export_only_uses_valid_store_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "store.json"
            export_dir = Path(tmp) / "export"
            store = w.empty_store()
            store["candidates"]["123"] = {
                "cik": "123", "ticker": "TEST", "score": 55,
            }
            store["snapshots"]["2026-12-23:123"] = {
                "snapshot_id": "2026-12-23:123", "timestamp": "2026-12-23T13:00:00Z",
                "ticker": "TEST", "cik": "123", "outcome": {
                    "status": "pending", "offering_announced": False},
            }
            w.save_store(store, store_path)
            import contextlib
            import io
            buf = io.StringIO()
            with patch.object(w, "run_watchlist",
                              side_effect=AssertionError("network run should not happen")), \
                    contextlib.redirect_stdout(buf):
                rc = w.main(["--store", str(store_path),
                             "--export", str(export_dir), "--export-only"])
            self.assertEqual(rc, 0)
            meta = json.loads((export_dir / "metadata.json").read_text())
            self.assertEqual(meta["snapshot_count"], 1)
            self.assertEqual(meta["outcome_records"], 1)
            self.assertEqual(len(json.loads((export_dir / "latest.json").read_text())), 1)
            self.assertIn('"exported_at"', buf.getvalue())

    def test_submission_circuit_breaker_keeps_backlog_and_exits_fast(self):
        feed = {
            str(cik): {"feed_forms": ["S-3"], "events": []}
            for cik in (101, 102, 103)
        }
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "watch.json"
            with patch.object(w, "discover_from_feeds", return_value=feed), \
                    patch.object(w, "get_submissions", side_effect=RuntimeError("network down")):
                result = w.run_watchlist(
                    now=NOW, store_path=store_path,
                    config={"max_consecutive_submission_errors": 2})
            self.assertTrue(result["stats"].get("submission_circuit_breaker"))
            self.assertEqual(result["stats"]["profiles_deferred"], 1)
            self.assertEqual(result["candidates"], [])
            stored = w.load_store(store_path)
            self.assertEqual(set(stored["discovery_backlog"]), {"101", "102", "103"})


class ScannerIntegrationTests(unittest.TestCase):
    def _load_scanner(self):
        fake_requests = types.ModuleType("requests")
        fake_requests.post = MagicMock()
        fake_requests.get = MagicMock()
        class FakeResponse:
            status_code = 200
        fake_bs4 = types.ModuleType("bs4")
        fake_bs4.BeautifulSoup = MagicMock()
        fake_google = types.ModuleType("google")
        fake_genai = types.ModuleType("google.genai")
        fake_genai.Client = MagicMock()
        fake_google.genai = fake_genai
        sys.modules.pop("scanner", None)
        with patch.dict(sys.modules, {
            "requests": fake_requests, "bs4": fake_bs4,
            "google": fake_google, "google.genai": fake_genai,
        }), patch.dict(os.environ, {
            "GEMINI_API_KEY": "mock", "DISCORD_WEBHOOK": "https://discord.com/api/webhooks/1/token",
        }):
            scanner = importlib.import_module("scanner")
        return scanner, fake_requests

    def test_existing_alert_payload_and_watchlist_embed_share_one_post(self):
        scanner, fake_requests = self._load_scanner()
        try:
            embed = {"title": "Dilution Proximity Watchlist", "fields": []}
            response = MagicMock(status_code=200)
            fake_requests.post.return_value = response
            scanner.send_discord("**alert**\n<https://www.sec.gov/x>", embeds=[embed])
            self.assertEqual(fake_requests.post.call_count, 1)
            payload = fake_requests.post.call_args.kwargs["json"]
            self.assertIn("**alert**", payload["content"])
            self.assertEqual(payload["embeds"], [embed])
            # Existing content-only behavior is unchanged (no embeds key).
            fake_requests.post.reset_mock()
            scanner.send_discord("✅ existing message")
            payload = fake_requests.post.call_args.kwargs["json"]
            self.assertEqual(payload, {"content": "✅ existing message"})
            # Long content remains capped within Discord's 2,000 char limit.
            fake_requests.post.reset_mock()
            scanner.send_discord("x" * 3000, embeds=[embed])
            self.assertLessEqual(len(fake_requests.post.call_args.kwargs["json"]["content"]), 2000)
            # Invalid embed rejection falls back to content-only post.
            fake_requests.post.reset_mock()
            fake_requests.post.side_effect = [MagicMock(status_code=400), MagicMock(status_code=200)]
            scanner.send_discord("live alert", embeds=[embed])
            self.assertEqual(fake_requests.post.call_count, 2)
            self.assertEqual(fake_requests.post.call_args_list[1].kwargs["json"], {"content": "live alert"})
        finally:
            sys.modules.pop("scanner", None)

    def test_watchlist_failure_never_blocks_live_alerts_and_empty_alerts_still_send_embed(self):
        scanner, fake_requests = self._load_scanner()
        try:
            with patch.object(scanner, "get_recent_filings", return_value=[{
                    "form": "S-1", "title": "S-1 - Example (123)", "index_url": "https://www.sec.gov/x"}]), \
                    patch.object(scanner, "get_filing_text", return_value="text"), \
                    patch.object(scanner, "analyze_with_ai", return_value="**EX (S-1)** — 1M shares"), \
                    patch.object(scanner, "send_discord") as send, \
                    patch.object(w, "run_watchlist", side_effect=RuntimeError("watchlist exploded")):
                scanner.main()
            send.assert_called_once()
            message, embeds = send.call_args.args[0], send.call_args.kwargs.get("embeds")
            self.assertIn("PRE-MARKET SEC WARRANT", message)
            self.assertEqual(embeds, [])

            embed = {"title": "Dilution Proximity Watchlist", "fields": []}
            with patch.object(scanner, "get_recent_filings", return_value=[]), \
                    patch.object(scanner, "send_discord") as send, \
                    patch.object(w, "run_watchlist", return_value={"payload": {"embeds": [embed]}}):
                scanner.main()
            send.assert_called_once()
            message, embeds = send.call_args.args[0], send.call_args.kwargs.get("embeds")
            self.assertIn("Pre-Market SEC Scan Complete", message)
            self.assertEqual(embeds, [embed])
        finally:
            sys.modules.pop("scanner", None)


if __name__ == "__main__":
    unittest.main()
