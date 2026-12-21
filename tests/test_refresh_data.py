import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("refresh_data", ROOT / "scripts" / "refresh_data.py")
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class ScannerDataTests(unittest.TestCase):


    def test_secondary_facts_keep_basis_provenance_and_annual_periods(self):
        csv_text = """symbol,sector,statement,line_item,reported_label,period_end,period_type,fiscal_year,basis,value,unit,currency,status,checks_passed,document_id,source_url,page,published_on,retrieved_on
FFC,Fertilizer,income_statement,revenue,Net sales,2025-12-31,annual,2025,consolidated,1000,PKR,PKR,admitted_checked,source_structure,psx:1,https://dps.psx.com.pk/download/document/1.pdf,10,2026-04-01,2026-10-01
FFC,Fertilizer,balance_sheet,total_assets,Total assets,2025-12-31,annual,2025,consolidated,5000,PKR,PKR,collected_checked,source_structure,psx:1,https://dps.psx.com.pk/download/document/1.pdf,11,2026-04-01,2026-10-01
FFC,Fertilizer,income_statement,revenue,Net sales,2024-12-31,annual,2024,consolidated,900,PKR,PKR,admitted_checked,source_structure,psx:2,https://dps.psx.com.pk/download/document/2.pdf,10,2025-04-01,2026-10-01
FFC,Fertilizer,income_statement,revenue,Net sales,2025-12-31,quarterly,2025,consolidated,250,PKR,PKR,admitted_checked,source_structure,psx:3,https://dps.psx.com.pk/download/document/3.pdf,2,2026-04-01,2026-10-01
FFC,Fertilizer,income_statement,revenue,Net sales,2025-12-31,annual,2025,standalone,800,PKR,PKR,admitted_checked,source_structure,psx:4,https://dps.psx.com.pk/download/document/4.pdf,10,2026-04-01,2026-10-01
"""
        result = MOD.parse_secondary_facts(csv_text, ["FFC", "MEBL"])
        ffc = result["companies"]["FFC"]
        self.assertEqual(ffc["status"], "available")
        self.assertEqual(ffc["basis"], "consolidated")
        self.assertEqual(ffc["years_available"], [2024, 2025])
        self.assertEqual(ffc["record_count"], 3)
        self.assertTrue(all(x["source_url"].startswith("https://dps.psx.com.pk/") for x in ffc["records"]))
        self.assertEqual(result["companies"]["MEBL"]["status"], "no_data")
        self.assertEqual(result["available_companies"], 1)

    def test_data_audit_counts_only_applicable_model_metrics(self):
        stocks = [
            {"coverage_pct": 43, "ranking_eligible": False, "peer_model": "Non-bank",
             "metric_details": {"roe": {"available": False}, "net_margin": {"available": True}}},
            {"coverage_pct": 70, "ranking_eligible": True, "peer_model": "Non-bank",
             "metric_details": {"roe": {"available": True}, "net_margin": {"available": True}}},
            {"coverage_pct": None, "ranking_eligible": False, "peer_model": "Investment company",
             "metric_details": {}},
        ]
        audit = MOD.build_data_audit(stocks)
        self.assertEqual(audit["company_count"], 3)
        self.assertEqual(audit["ranking_eligible"], 1)
        self.assertEqual(audit["coverage_buckets"]["40-59%"], 1)
        self.assertEqual(audit["coverage_buckets"]["70%+"], 1)
        nonbank = next(x for x in audit["models"] if x["model"] == "Non-bank")
        roe = next(x for x in nonbank["metrics"] if x["metric"] == "roe")
        self.assertEqual(roe["applicable"], 2)
        self.assertEqual(roe["available"], 1)
        self.assertEqual(roe["coverage_pct"], 50.0)

    def test_fractional_percentages_are_normalized(self):
        self.assertAlmostEqual(MOD.norm_pct(0.0545), 5.45)
        self.assertAlmostEqual(MOD.norm_pct(0.6094), 60.94)
        self.assertAlmostEqual(MOD.norm_pct(5.45), 5.45)
        self.assertIsNone(MOD.norm_pct(None))

    def test_investment_company_is_not_misclassified_as_bank(self):
        self.assertEqual(MOD.sector_model("INV. BANKS / INV. COS. / SECURITIES COS."), "investment_company")
        self.assertEqual(MOD.sector_model("COMMERCIAL BANKS"), "bank")

    def test_investment_company_is_not_scored_as_an_industrial(self):
        row = {"sector": "INV. BANKS / INV. COS. / SECURITIES COS.", "fundamentals": {"pe": 8.0}}
        MOD.score(row)
        self.assertIsNone(row["score"])
        self.assertFalse(row["ranking_eligible"])
        self.assertIn("specialist model", row["peer_model"])

    def test_sector_relative_pe_replaces_absolute_pe_without_double_counting(self):
        row = {"sector": "CEMENT", "fundamentals": {"pe": 10.0, "pe_sector_premium_pct": -25.0}}
        MOD.score(row)
        self.assertIn("pe_sector_premium_pct", row["metric_details"])
        self.assertNotIn("pe", row["metric_details"])
        self.assertEqual(row["metric_details"]["pe_sector_premium_pct"]["max"], 8)

    def test_cagr_does_not_skip_loss_years(self):
        self.assertIsNone(MOD.cagr([10, -2, 20]))
        self.assertAlmostEqual(MOD.cagr([100, 110, 121]), 10.0)

    def test_annual_statement_rows_produce_five_year_growth_and_margin(self):
        rows = []
        for i, year in enumerate(range(2021, 2027)):
            revenue = 100.0 * (1.10 ** i)
            rows.append({"period_type": "annual", "period_label": f"FY {year}",
                         "revenue": revenue, "eps": 10.0 * (1.10 ** i),
                         "net_profit": revenue * 0.10, "gross_profit": revenue * 0.30})
        f = MOD.norm_stock("TEST", {}, rows, [])
        self.assertAlmostEqual(f["revenue_cagr_5y"], 10.0, places=5)
        self.assertAlmostEqual(f["eps_cagr_5y"], 10.0, places=5)
        self.assertEqual(f["positive_eps_years_5y"], 5)
        self.assertAlmostEqual(f["net_margin"], 10.0, places=5)
        self.assertAlmostEqual(f["gross_margin"], 30.0, places=5)

    def test_three_year_growth_is_used_when_only_four_annual_rows_exist(self):
        rows = []
        for i, year in enumerate(range(2022, 2026)):
            revenue = 100.0 * (1.10 ** i)
            rows.append({"period_type": "annual", "period_label": str(year),
                         "revenue": revenue, "eps": 10.0 * (1.10 ** i),
                         "net_profit": revenue * 0.10})
        f = MOD.norm_stock("TEST", {}, rows, [])
        self.assertIsNone(f["revenue_cagr_5y"])
        self.assertAlmostEqual(f["revenue_cagr_3y"], 10.0, places=5)
        self.assertAlmostEqual(f["eps_cagr_3y"], 10.0, places=5)
        self.assertEqual(f["positive_eps_years_4y"], 4)
        row = {"sector": "FERTILIZER", "fundamentals": f}
        MOD.score(row)
        self.assertTrue(row["metric_details"]["revenue_cagr_3y"]["available"])
        self.assertNotIn("revenue_cagr_5y", row["metric_details"])

    def test_dividend_years_are_distinct_and_limited_to_five_years(self):
        current = MOD.dt.datetime.now(MOD.dt.timezone.utc).year
        records = [{"fiscal_year": y, "cash_per_share": 2.0} for y in range(current - 5, current + 1)]
        fundamentals = MOD.norm_stock("TEST", {}, {}, records)
        self.assertEqual(fundamentals["dividend_years_5y"], 5)

    def test_low_coverage_has_no_rank_or_quality_score(self):
        row = {"sector": "FERTILIZER", "fundamentals": {"pe": 8.0}}
        MOD.score(row)
        self.assertFalse(row["ranking_eligible"])
        self.assertIsNone(row["score"])
        self.assertEqual(row["signal"], "INSUFFICIENT DATA")

    def test_provider_ema200_is_used_when_available(self):
        research = {"technicals": {"moving_averages": {"ema": [
            {"period": 20, "value": 110.0}, {"period": 200, "value": 95.5}
        ]}}}
        self.assertAlmostEqual(MOD.provider_ema200(research), 95.5)

    def test_price_history_without_full_year_does_not_claim_one_year_return(self):
        bars = [{"trade_date": f"2026-01-{day:02d}", "close": 100 + day, "adjusted_close": 100 + day}
                for day in range(1, 29)]
        trend = MOD.trend_from_bars(bars)
        self.assertIsNone(trend["return_1y_pct"])
        self.assertEqual(trend["observations"], 28)
        self.assertIsNone(trend["ema200"])
        self.assertIsNone(trend["max_drawdown_1y_pct"])
        self.assertAlmostEqual(trend["return_30d_pct"], (128 / 101 - 1) * 100, places=2)
        self.assertEqual(trend["max_drawdown_30d_pct"], 0.0)

    def test_ema200_requires_at_least_200_price_observations(self):
        import datetime
        start = datetime.date(2025, 1, 1)
        bars = [{"trade_date": (start + datetime.timedelta(days=i)).isoformat(),
                 "close": 100 + i * 0.1, "adjusted_close": 100 + i * 0.1}
                for i in range(250)]
        trend = MOD.trend_from_bars(bars)
        self.assertIsNotNone(trend["ema200"])
        self.assertEqual(trend["observations"], 250)


if __name__ == "__main__":
    unittest.main()
