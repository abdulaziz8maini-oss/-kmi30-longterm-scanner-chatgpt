import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("refresh_data", ROOT / "scripts" / "refresh_data.py")
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class ScannerDataTests(unittest.TestCase):


    def test_psxdata_history_normalizes_raw_ohlcv_rows(self):
        body = {"data": [
            {"date": "2026-01-02", "open": "10.1", "high": "11", "low": "10", "close": "10.5", "volume": "1200"},
            {"date": "2026-01-01", "open": "9.8", "high": "10.2", "low": "9.7", "close": "10", "volume": "900"},
            {"date": "bad-date", "close": "99", "volume": "1"},
            {"date": "2026-01-03", "close": None, "volume": "1"},
        ]}
        rows = MOD.parse_psxdata_price_history(body)
        self.assertEqual([x["date"] for x in rows], ["2026-01-01", "2026-01-02"])
        self.assertEqual(rows[0]["close"], 10.0)
        self.assertEqual(rows[1]["volume"], 1200.0)
        self.assertIsNone(rows[1]["adjusted_close"])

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
        self.assertIn("Specialist investment", row["ranking_block_reason"])
        self.assertEqual(row["signal"], "MANUAL REVIEW")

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

    def test_low_coverage_is_scored_without_a_60_percent_cutoff(self):
        row = {"sector": "FERTILIZER", "fundamentals": {"pe": 8.0}}
        MOD.score(row)
        self.assertTrue(row["ranking_eligible"])
        self.assertEqual(row["score"], 100.0)
        self.assertEqual(row["coverage_pct"], 8)
        self.assertEqual(row["data_confidence"], "LIMITED")
        self.assertEqual(row["signal"], "LIMITED DATA WATCH")

    def test_high_normalized_score_with_under_40_coverage_is_limited_watch(self):
        row = {"sector": "FERTILIZER", "fundamentals": {"pe": 8.0}}
        MOD.score(row)
        self.assertGreater(row["score"], 75)
        self.assertLess(row["coverage_pct"], 40)
        self.assertEqual(row["signal"], "LIMITED DATA WATCH")

    def test_40_percent_coverage_can_receive_normal_quality_label(self):
        row = {"sector": "FERTILIZER", "fundamentals": {
            "net_margin": 15.0, "revenue_cagr_3y": 15.0,
            "eps_cagr_3y": 15.0, "positive_eps_years_4y": 4,
            "debt_to_equity": 0.2, "interest_coverage": 5.0,
            "current_ratio": 1.5, "fcf_positive_years_5y": 4, "pe": 10.0
        }}
        MOD.score(row)
        self.assertGreaterEqual(row["coverage_pct"], 40)
        self.assertNotEqual(row["signal"], "LIMITED DATA WATCH")

    def test_high_score_with_missing_core_financial_groups_stays_limited_watch(self):
        row = {"sector": "FERTILIZER", "fundamentals": {
            "net_margin": 15.0, "revenue_cagr_3y": 15.0,
            "eps_cagr_3y": 15.0, "positive_eps_years_4y": 4,
            "debt_to_equity": 0.2, "interest_coverage": 5.0,
            "current_ratio": 1.5, "pe": 10.0
        }}
        MOD.score(row)
        self.assertGreaterEqual(row["coverage_pct"], 40)
        self.assertFalse(row["core_evidence_complete"])
        self.assertIn("cash_flow", row["core_evidence_gaps"])
        self.assertEqual(row["signal"], "LIMITED DATA WATCH")
        self.assertEqual(row["data_confidence"], "LIMITED")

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

    def test_raw_price_history_is_explicitly_not_corporate_action_adjusted(self):
        import datetime
        start = datetime.date(2021, 1, 1)
        bars = [{"trade_date": (start + datetime.timedelta(days=i)).isoformat(),
                 "close": 100 + i * 0.1, "adjusted_close": None}
                for i in range(1900)]
        trend = MOD.trend_from_bars(bars)
        self.assertEqual(trend["performance_basis"], "raw_close_unadjusted")
        self.assertFalse(trend["corporate_action_adjusted"])
        self.assertIsNotNone(trend["price_cagr_5y_pct"])
        self.assertEqual(trend["history_basis"],
                         "raw close; not adjusted for dividends, bonuses or splits")

    def test_adjusted_price_series_is_used_only_when_complete(self):
        import datetime
        start = datetime.date(2021, 1, 1)
        bars = [{"trade_date": (start + datetime.timedelta(days=i)).isoformat(),
                 "close": 100 + i * 0.1, "adjusted_close": 90 + i * 0.1}
                for i in range(1900)]
        trend = MOD.trend_from_bars(bars)
        self.assertEqual(trend["performance_basis"], "adjusted_close")
        self.assertTrue(trend["corporate_action_adjusted"])
        self.assertIsNotNone(trend["price_cagr_5y_pct"])

    def test_ema200_requires_at_least_200_price_observations(self):
        import datetime
        start = datetime.date(2025, 1, 1)
        bars = [{"trade_date": (start + datetime.timedelta(days=i)).isoformat(),
                 "close": 100 + i * 0.1, "adjusted_close": 100 + i * 0.1}
                for i in range(250)]
        trend = MOD.trend_from_bars(bars)
        self.assertIsNotNone(trend["ema200"])
        self.assertEqual(trend["observations"], 250)


    def test_open_doors_parser_keeps_original_units_and_source_provenance(self):
        html = """<table><tr><th>Symbol</th><th>Year</th><th>Year End</th><th>Share Capital</th><th>Face Value</th><th>Shares</th><th>Equity</th><th>Assets</th><th>Sales</th><th>Interest Ex.</th><th>EBT</th><th>Net Income</th><th>EPS</th><th>Dividend %</th></tr>
        <tr><td>OGDC</td><td>2025</td><td>2025-06-30</td><td>43000</td><td>10</td><td>4300</td><td>500000</td><td>900000</td><td>400000</td><td>2000</td><td>100000</td><td>80000</td><td>18.6</td><td>40</td></tr>
        <tr><td>FFC</td><td>2024</td><td>2024-12-31</td><td>12000</td><td>10</td><td>1200</td><td>200000</td><td>300000</td><td>250000</td><td>1000</td><td>70000</td><td>60000</td><td>50</td><td>100</td></tr></table>"""
        result = MOD.parse_open_doors_financials(html, ["OGDC", "FFC", "MEBL"])
        self.assertEqual(result["available_companies"], 2)
        self.assertEqual(result["companies"]["OGDC"][0]["fiscal_year"], 2025)
        self.assertEqual(result["companies"]["OGDC"][0]["values"]["net_income"], 80000)
        self.assertIn("not stated", result["companies"]["OGDC"][0]["unit"])
        self.assertIn("opendoors.pk", result["companies"]["OGDC"][0]["source_url"])
        self.assertEqual(result["companies"]["MEBL"], [])

    def test_superx_parser_extracts_explicit_annual_values(self):
        html = """<table><tr><th>Year</th><th>Earnings per share (Rs)</th><th>Sales</th><th>Gross margin</th><th>Net profit as a share of sales</th><th>Change in earnings per share on the year before</th></tr>
        <tr><td>Year to 31 Dec 2025</td><td>51.69</td><td>Rs 432.4 bn</td><td>30.2%</td><td>17.0%</td><td>+13.6%</td></tr>
        <tr><td>Year to 31 Dec 2024</td><td>45.49</td><td>Rs 373.5 bn</td><td>34.1%</td><td>17.3%</td><td>+95.1%</td></tr></table>"""
        result = MOD.parse_superx_financials(html, "FFC")
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["years_available"], [2024, 2025])
        latest = result["records"][0]
        self.assertEqual(latest["fiscal_year"], 2025)
        self.assertEqual(latest["values"]["sales"], 432400000000)
        self.assertEqual(latest["values"]["earnings_per_share_rs"], 51.69)
        self.assertIn("superx.pk", latest["source_url"])

    def test_display_amount_parser_handles_units_and_missing_values(self):
        self.assertEqual(MOD._display_number("Rs 432.4 bn"), 432400000000)
        self.assertEqual(MOD._display_number("(1,250.5)"), -1250.5)
        self.assertEqual(MOD._display_number("17.0%"), 17.0)
        self.assertIsNone(MOD._display_number("—"))


    def test_pypsx_source_is_optional_without_credentials(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"PYPSX_API_KEY_ID": "", "PYPSX_API_SECRET_KEY": ""}):
            result = MOD.load_pypsx_financials(["OGDC", "FFC"])
        self.assertEqual(result["status"], "requires_credentials")
        self.assertEqual(result["available_companies"], 0)
        self.assertEqual(result["companies"]["OGDC"]["status"], "not_configured")


    def test_open_doors_loader_uses_company_profile_page(self):
        from unittest.mock import patch, Mock
        html = """<table><tr><th>Symbol</th><th>Year</th><th>Year End</th><th>Share Capital</th><th>Face Value</th><th>Shares</th><th>Equity</th><th>Assets</th><th>Sales</th><th>Interest Ex.</th><th>EBT</th><th>Net Income</th><th>EPS</th><th>Dividend %</th></tr>
        <tr><td>FFC</td><td>2018</td><td>2018-12-31</td><td>100</td><td>10</td><td>10</td><td>200</td><td>300</td><td>250</td><td>2</td><td>80</td><td>60</td><td>6</td><td>50</td></tr></table>"""
        response = Mock()
        response.text = html
        response.raise_for_status.return_value = None
        with patch.object(MOD.S, "get", return_value=response) as get_mock, patch.object(MOD.time, "sleep"):
            result = MOD.load_open_doors_financials(["FFC"], {"FFC": "Fauji Fertilizer Company Limited"})
        self.assertEqual(result["available_companies"], 1)
        self.assertEqual(result["companies"]["FFC"][0]["fiscal_year"], 2018)
        self.assertIn("symbol=FFC", get_mock.call_args.args[0])
        self.assertIn("Fauji+Fertilizer+Company+Limited", get_mock.call_args.args[0])


    def test_secondary_psx_facts_derive_only_verified_same_basis_ratios(self):
        records = []
        rows = {
            2024: {
                "balance_sheet": {"total_equity": 200, "total_assets": 500,
                                  "total_current_assets": 180, "total_current_liabilities": 90,
                                  "short_term_borrowings": 20, "long_term_borrowings": 30},
                "income_statement": {"profit_after_tax": 30, "revenue": 200,
                                     "profit_before_tax": 40, "operating_profit": 30, "finance_cost": -5},
                "cash_flow": {"operating_cash_flow": 50, "capital_expenditure": -20}},
            2025: {
                "balance_sheet": {"total_equity": 220, "total_assets": 550,
                                  "total_current_assets": 210, "total_current_liabilities": 100,
                                  "short_term_borrowings": 25, "long_term_borrowings": 35},
                "income_statement": {"profit_after_tax": 36, "revenue": 240,
                                     "profit_before_tax": 50, "operating_profit": 36, "finance_cost": -4},
                "cash_flow": {"operating_cash_flow": 60, "capital_expenditure": -25}}
        }
        for year, sections in rows.items():
            for statement, items in sections.items():
                for line, value in items.items():
                    records.append({
                        "fiscal_year": year, "period_end": f"{year}-12-31",
                        "statement": statement, "line_item": line, "value": value,
                        "unit": "PKR", "basis": "consolidated",
                        "status": "admitted_checked",
                        "source_url": f"https://dps.psx.com.pk/download/document/{year}.pdf",
                        "page": "10"
                    })
        company = {"status": "available", "basis": "consolidated",
                   "years_available": [2024, 2025], "records": records}
        result = MOD.derive_fundamentals_from_secondary(company)
        self.assertAlmostEqual(result["values"]["roe"], 36 / 210 * 100, places=3)
        self.assertAlmostEqual(result["values"]["roa"], 36 / 525 * 100, places=3)
        self.assertAlmostEqual(result["values"]["current_ratio"], 2.1, places=3)
        self.assertAlmostEqual(result["values"]["debt_to_equity"], 60 / 220, places=3)
        self.assertAlmostEqual(result["values"]["interest_coverage"], 9.0, places=3)
        self.assertEqual(result["details"]["interest_coverage"]["formula"],
                         "reported operating_profit / absolute(finance_cost expense)")
        self.assertAlmostEqual(result["values"]["fcf_to_net_income"], 35 / 36, places=3)
        self.assertIn("source_facts", result["details"]["roe"])
        self.assertTrue(all(x["source_url"].startswith("https://dps.psx.com.pk/") for x in result["details"]["roe"]["source_facts"]))
        self.assertNotIn("fcf_positive_years_5y", result["values"])
        self.assertIn("roe", result["scoring_values"])
        self.assertTrue(result["details"]["roe"]["scoring_eligible"])
        roe_inputs = result["details"]["roe"]["source_facts"]
        self.assertEqual(len(roe_inputs), 3)
        self.assertEqual(
            {(x["fiscal_year"], x["line_item"]) for x in roe_inputs},
            {(2024, "total_equity"), (2025, "total_equity"), (2025, "profit_after_tax")}
        )
        self.assertTrue(all(x.get("period_end") for x in roe_inputs))

    def test_secondary_facts_reject_unverified_units_and_mixed_basis(self):
        base = {"fiscal_year": 2025, "period_end": "2025-12-31",
                "statement": "balance_sheet", "line_item": "total_equity",
                "value": 100, "unit": "unknown", "basis": "consolidated",
                "status": "admitted_checked",
                "source_url": "https://dps.psx.com.pk/download/document/1.pdf"}
        company = {"status": "available", "basis": "consolidated", "records": [base]}
        result = MOD.derive_fundamentals_from_secondary(company)
        self.assertEqual(result["status"], "no_derivable_metrics")
        base["unit"] = "PKR"
        base["basis"] = "standalone"
        result = MOD.derive_fundamentals_from_secondary(company)
        self.assertEqual(result["status"], "no_derivable_metrics")
        base["basis"] = "consolidated"
        base["status"] = "unverified"
        result = MOD.derive_fundamentals_from_secondary(company)
        self.assertEqual(result["status"], "no_derivable_metrics")

    def test_total_liabilities_are_not_misused_as_interest_bearing_debt(self):
        records = [
            {"fiscal_year": 2025, "period_end": "2025-12-31",
             "statement": "balance_sheet", "line_item": "total_liabilities",
             "value": 900, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked",
             "source_url": "https://dps.psx.com.pk/download/document/1.pdf"},
            {"fiscal_year": 2025, "period_end": "2025-12-31",
             "statement": "balance_sheet", "line_item": "total_equity",
             "value": 100, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked",
             "source_url": "https://dps.psx.com.pk/download/document/1.pdf"}
        ]
        result = MOD.derive_fundamentals_from_secondary(
            {"status": "available", "basis": "consolidated", "records": records})
        self.assertNotIn("debt_to_equity", result["values"])


    def test_secondary_cagr_does_not_skip_loss_years(self):
        records = []
        for year, revenue in [(2022, 100), (2023, -10), (2024, 120), (2025, 130)]:
            records.append({
                "fiscal_year": year, "period_end": f"{year}-12-31",
                "statement": "income_statement", "line_item": "revenue",
                "value": revenue, "unit": "PKR", "basis": "consolidated",
                "status": "admitted_checked",
                "source_url": "https://dps.psx.com.pk/download/document/1.pdf"
            })
        result = MOD.derive_fundamentals_from_secondary(
            {"status": "available", "basis": "consolidated", "records": records})
        self.assertNotIn("revenue_cagr_3y", result["values"])


    def test_secondary_facts_retains_six_years_for_true_five_year_cagr(self):
        lines = ["symbol,sector,statement,line_item,reported_label,period_end,period_type,fiscal_year,basis,value,unit,currency,status,checks_passed,document_id,source_url,page,published_on,retrieved_on"]
        for year in range(2020, 2026):
            lines.append(f"FFC,Fertilizer,income_statement,revenue,Revenue,{year}-12-31,annual,{year},consolidated,{100 * (1.1 ** (year-2020))},PKR,PKR,admitted_checked,source_structure,psx:{year},https://dps.psx.com.pk/download/document/{year}.pdf,10,2026-04-01,2026-10-01")
        result = MOD.parse_secondary_facts("\n".join(lines), ["FFC"])
        company = result["companies"]["FFC"]
        self.assertEqual(company["years_available"], list(range(2020, 2026)))
        derived = MOD.derive_fundamentals_from_secondary(company)
        self.assertAlmostEqual(derived["values"]["revenue_cagr_5y"], 10.0, places=5)


    def test_interest_coverage_is_not_inferred_from_profit_before_tax(self):
        records = [
            {"fiscal_year": 2025, "period_end": "2025-12-31",
             "statement": "income_statement", "line_item": "profit_before_tax",
             "value": 100, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked",
             "source_url": "https://dps.psx.com.pk/download/document/1.pdf"},
            {"fiscal_year": 2025, "period_end": "2025-12-31",
             "statement": "income_statement", "line_item": "finance_cost",
             "value": -10, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked",
             "source_url": "https://dps.psx.com.pk/download/document/1.pdf"}
        ]
        result = MOD.derive_fundamentals_from_secondary(
            {"status": "available", "basis": "consolidated", "records": records})
        self.assertNotIn("interest_coverage", result["values"])

    def test_interest_coverage_uses_reported_operating_profit_not_pbt(self):
        records = [
            {"fiscal_year": 2025, "period_end": "2025-12-31",
             "statement": "income_statement", "line_item": "profit_before_tax",
             "value": 100, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked",
             "source_url": "https://dps.psx.com.pk/download/document/1.pdf"},
            {"fiscal_year": 2025, "period_end": "2025-12-31",
             "statement": "income_statement", "line_item": "operating_profit",
             "value": 40, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked",
             "source_url": "https://dps.psx.com.pk/download/document/1.pdf"},
            {"fiscal_year": 2025, "period_end": "2025-12-31",
             "statement": "income_statement", "line_item": "finance_cost",
             "value": -10, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked",
             "source_url": "https://dps.psx.com.pk/download/document/1.pdf"}
        ]
        result = MOD.derive_fundamentals_from_secondary(
            {"status": "available", "basis": "consolidated", "records": records})
        self.assertEqual(result["values"]["interest_coverage"], 4.0)
        self.assertEqual(result["details"]["interest_coverage"]["source_facts"][0]["line_item"],
                         "operating_profit")

    def test_collected_checked_metrics_are_display_only_not_scored(self):
        records = [
            {"fiscal_year": 2024, "period_end": "2024-12-31",
             "statement": "balance_sheet", "line_item": "total_equity",
             "value": 100, "unit": "PKR", "basis": "consolidated",
             "status": "collected_checked",
             "source_url": "https://dps.psx.com.pk/download/document/1.pdf"},
            {"fiscal_year": 2025, "period_end": "2025-12-31",
             "statement": "balance_sheet", "line_item": "total_equity",
             "value": 120, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked",
             "source_url": "https://dps.psx.com.pk/download/document/2.pdf"},
            {"fiscal_year": 2025, "period_end": "2025-12-31",
             "statement": "income_statement", "line_item": "profit_after_tax",
             "value": 24, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked",
             "source_url": "https://dps.psx.com.pk/download/document/2.pdf"}
        ]
        result = MOD.derive_fundamentals_from_secondary(
            {"status": "available", "basis": "consolidated", "records": records})
        self.assertIn("roe", result["values"])
        self.assertNotIn("roe", result["scoring_values"])
        self.assertFalse(result["details"]["roe"]["scoring_eligible"])
        self.assertIn("structural/source checks", result["details"]["roe"]["confidence_note"])


    def test_annual_facts_with_multiple_period_end_dates_are_excluded(self):
        records = [
            {"fiscal_year": 2025, "period_end": "2025-06-30", "statement": "income_statement",
             "line_item": "profit_after_tax", "value": 50, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked", "source_url": "https://dps.psx.com.pk/download/document/1.pdf"},
            {"fiscal_year": 2025, "period_end": "2025-12-31", "statement": "balance_sheet",
             "line_item": "total_equity", "value": 100, "unit": "PKR", "basis": "consolidated",
             "status": "admitted_checked", "source_url": "https://dps.psx.com.pk/download/document/2.pdf"},
        ]
        result = MOD.derive_fundamentals_from_secondary(
            {"status": "available", "basis": "consolidated", "records": records})
        self.assertEqual(result["years_available"], [])
        self.assertEqual(result["excluded_ambiguous_period_years"], [2025])
        self.assertTrue(result["data_quality_warnings"])
        self.assertEqual(result["values"], {})

    def test_growth_is_not_compared_across_changed_fiscal_year_end(self):
        records = []
        for year, revenue, end in [
            (2022, 100, "2022-06-30"), (2023, 110, "2023-06-30"),
            (2024, 120, "2024-09-30"), (2025, 130, "2025-09-30")
        ]:
            records.append({
                "fiscal_year": year, "period_end": end, "statement": "income_statement",
                "line_item": "revenue", "value": revenue, "unit": "PKR",
                "basis": "consolidated", "status": "admitted_checked",
                "source_url": "https://dps.psx.com.pk/download/document/1.pdf"
            })
        result = MOD.derive_fundamentals_from_secondary(
            {"status": "available", "basis": "consolidated", "records": records})
        self.assertNotIn("revenue_cagr_3y", result["values"])

    def test_non_pkr_currency_facts_are_excluded(self):
        record = {"fiscal_year": 2025, "period_end": "2025-12-31",
                  "statement": "income_statement", "line_item": "revenue",
                  "value": 100, "unit": "PKR", "currency": "USD",
                  "basis": "consolidated", "status": "admitted_checked",
                  "source_url": "https://dps.psx.com.pk/download/document/1.pdf"}
        result = MOD.derive_fundamentals_from_secondary(
            {"status": "available", "basis": "consolidated", "records": [record]})
        self.assertEqual(result["values"], {})

    def test_same_tier_conflicting_duplicate_fact_is_marked_not_arbitrarily_selected(self):
        csv_text = """symbol,statement,line_item,period_end,period_type,fiscal_year,basis,value,unit,currency,status,source_url
FFC,income_statement,revenue,2025-12-31,annual,2025,consolidated,100,PKR,PKR,admitted_checked,https://dps.psx.com.pk/download/document/1.pdf
FFC,income_statement,revenue,2025-12-31,annual,2025,consolidated,120,PKR,PKR,admitted_checked,https://dps.psx.com.pk/download/document/2.pdf
"""
        parsed = MOD.parse_secondary_facts(csv_text, ["FFC"])
        fact = parsed["companies"]["FFC"]["records"][0]
        self.assertTrue(fact.get("conflict"))
        self.assertEqual(fact.get("conflicting_values"), [100.0, 120.0])
        derived = MOD.derive_fundamentals_from_secondary(parsed["companies"]["FFC"])
        self.assertEqual(derived["values"], {})

    def test_mlcf_acquisition_year_blocks_non_comparable_return_and_growth_metrics(self):
        records = []
        def add(year, statement, line, value):
            records.append({
                "fiscal_year": year, "period_end": f"{year}-06-30",
                "statement": statement, "line_item": line, "value": value,
                "unit": "PKR/SHARE" if line == "basic_eps" else "PKR",
                "currency": "PKR", "basis": "consolidated",
                "status": "admitted_checked",
                "source_url": "https://dps.psx.com.pk/download/document/281787.pdf"
            })
        for year, revenue, eps in [
            (2023, 1000, 5.0), (2024, 1100, 6.0),
            (2025, 1200, 8.0), (2026, 1500, 9.0)
        ]:
            add(year, "income_statement", "revenue", revenue)
            add(year, "income_statement", "basic_eps", eps)
        add(2025, "balance_sheet", "total_equity", 700)
        add(2026, "balance_sheet", "total_equity", 900)
        add(2025, "balance_sheet", "total_assets", 1200)
        add(2026, "balance_sheet", "total_assets", 2400)
        add(2026, "income_statement", "profit_after_tax", 120)
        add(2026, "balance_sheet", "short_term_borrowings", 100)
        add(2026, "balance_sheet", "long_term_borrowings", 300)
        result = MOD.derive_fundamentals_from_secondary(
            {"status": "available", "basis": "consolidated", "records": records},
            symbol="MLCF")
        for metric in ("roe", "roa", "revenue_cagr_3y", "eps_cagr_3y"):
            self.assertIn(metric, result["values"])
            self.assertNotIn(metric, result["scoring_values"])
            self.assertFalse(result["details"][metric]["scoring_eligible"])
            self.assertTrue(result["details"][metric]["comparability_events"])
        self.assertIn("debt_to_equity", result["scoring_values"])
        self.assertTrue(any("Pioneer Cement" in w for w in result["data_quality_warnings"]))

    def test_mlcf_non_comparable_period_rule_does_not_apply_to_other_symbols(self):
        records = []
        for year in (2025, 2026):
            for line, value in (
                ("total_equity", 700 + year - 2025),
                ("total_assets", 1200 + year - 2025),
            ):
                records.append({
                    "fiscal_year": year, "period_end": f"{year}-06-30",
                    "statement": "balance_sheet", "line_item": line, "value": value,
                    "unit": "PKR", "basis": "consolidated", "status": "admitted_checked",
                    "source_url": "https://dps.psx.com.pk/download/document/1.pdf"
                })
            records.append({
                "fiscal_year": year, "period_end": f"{year}-06-30",
                "statement": "income_statement", "line_item": "profit_after_tax",
                "value": 100, "unit": "PKR", "basis": "consolidated",
                "status": "admitted_checked",
                "source_url": "https://dps.psx.com.pk/download/document/1.pdf"
            })
        result = MOD.derive_fundamentals_from_secondary(
            {"status": "available", "basis": "consolidated", "records": records},
            symbol="FFC")
        self.assertIn("roe", result["scoring_values"])
        self.assertNotIn("Pioneer Cement", " ".join(result["data_quality_warnings"]))


    def test_technical_module_uses_sma200_and_exact_30_session_return(self):
        import datetime
        start=datetime.date(2025,1,1)
        bars=[{"date":(start+datetime.timedelta(days=i)).isoformat(),"close":100+i,"adjusted_close":100+i}
              for i in range(300)]
        result=MOD.technical_risk_analysis(bars,current_price=399,fundamental_signal="HIGH QUALITY CANDIDATE")
        self.assertAlmostEqual(result["sma200"],(200+399)/2,places=6)
        self.assertAlmostEqual(result["return_30_sessions_pct"],((399/369)-1)*100,places=2)
        self.assertEqual(result["trend_status"],"Above 200 DMA")

    def test_technical_module_drawdown_and_volatility_and_missing_history(self):
        import datetime
        start=datetime.date(2025,1,1)
        closes=[100+i*0.5 for i in range(260)]
        closes[-30:]=[closes[-31]-i*2 for i in range(30)]
        bars=[{"date":(start+datetime.timedelta(days=i)).isoformat(),"close":v,"adjusted_close":v}
              for i,v in enumerate(closes)]
        result=MOD.technical_risk_analysis(bars)
        self.assertIsNotNone(result["maximum_drawdown_pct"])
        self.assertIsNotNone(result["volatility_30d_pct"])
        self.assertIsNotNone(result["volatility_90d_pct"])
        self.assertTrue(result["corporate_action_adjusted"])
        short=MOD.technical_risk_analysis(bars[:25])
        self.assertIsNone(short["sma200"])
        self.assertIsNone(short["return_30_sessions_pct"])
        self.assertIsNone(short["volatility_30d_pct"])
        self.assertIsNone(short["technical_score"])
        self.assertEqual(short["technical_score_available_weight"],20)

    def test_technical_module_flags_raw_price_basis_and_separate_score(self):
        import datetime
        start=datetime.date(2025,1,1)
        bars=[{"date":(start+datetime.timedelta(days=i)).isoformat(),"close":100+i*0.2,"adjusted_close":None}
              for i in range(300)]
        result=MOD.technical_risk_analysis(bars,fundamental_signal="HIGH QUALITY CANDIDATE")
        self.assertEqual(result["price_basis"],"raw_close_unadjusted")
        self.assertFalse(result["corporate_action_adjusted"])
        self.assertGreaterEqual(result["technical_score"],0)
        self.assertLessEqual(result["technical_score"],100)
        self.assertIn(result["entry_timing"],("Favourable","Watchlist","Caution","Overheated"))
        self.assertIn("RAW / UNADJUSTED",result["timing_warning"])


if __name__ == "__main__":
    unittest.main()
