# KMI-30 PSX Long-Term Quality Scanner

A static website and scheduled data-refresh workflow for long-term fundamental research of the KMI-30 universe. It is not a trading-signal product.

## Deploy
1. Create a GitHub repository and upload the contents of this folder.
2. In Settings → Pages, choose **Deploy from a branch**, branch `main`, folder `/ (root)`.
3. Open Actions and manually run **Refresh PSX KMI-30 data** once.
4. Open the GitHub Pages URL. Scheduled refresh runs on weekdays; GitHub Actions availability and provider rate limits apply.

## Data integrations
The refresh script uses the documented PSX Lens API endpoints: `/v1/stocks/{symbol}`, `/v1/financials/{symbol}`, and `/v1/dividends/{symbol}`. Its public documentation describes company profiles/ratios, annual and quarterly financials, dividend histories, and KMI-30/index data. API response schemas can change. The script uses explicit field aliases and only computes 5-year CAGR/positive-EPS years from annual rows it can identify. It does not invent missing values. Review the API docs and its terms before relying on or redistributing the data.

If the provider's KMI-30 constituent endpoint is unavailable, the script uses a fallback list. That list must be checked against the latest official PSX recomposition notice. KMI-30 membership is a useful Shariah-screened starting universe, not a guarantee of permanent Shariah status. Verify the latest PSX/Meezan screening information before investment.

## Long-term quality model (100 points)

### Non-bank companies
- Profitability (20): ROE, net margin, ROA.
- Growth (20): 5-year revenue CAGR, 5-year EPS CAGR, profitable EPS years.
- Balance sheet (20): debt/equity, interest coverage, current ratio.
- Cash flow (15): positive FCF years and FCF/net-income conversion.
- Valuation (15): P/E, P/B, EV/EBITDA.
- Dividends (10): dividend-paying years and payout ratio.

### Banks — separate peer model
- Profitability (20): ROE, NIM, ROA.
- Growth (20): 5-year revenue and EPS growth.
- Capital adequacy / asset quality (20): CAR, infection/NPL ratio, provision coverage.
- Efficiency / deposits (15): cost-to-income, CASA, deposit growth.
- Valuation (15): P/E, P/B, dividend yield.
- Shareholder returns (10): dividend consistency and payout ratio.

Banks are not scored with industrial debt/equity, current-ratio or FCF assumptions. Thresholds are screening heuristics and should be compared within the same sector, not treated as universal fair-value rules.

## Sector-specific context (display-only unless explicitly scored above)
- Cement: gross/EBITDA margins, net debt/EBITDA, capacity utilisation.
- Fertilizer: gross/EBITDA margins and capacity utilisation.
- Oil & gas: production growth, reserve-replacement ratio, lifting cost, margins and leverage.
- Power: receivable days, plant availability, net debt/EBITDA.
- Textiles: margins, inventory days, receivable days.
- Technology: recurring revenue, export revenue, gross margin.

These metrics are shown only when a source field is available. They are not imputed and do not change the base score. The sector mapping and provider's classification should be checked; some diversified groups may not fit a single peer group.

## Data quality rules
- A missing metric earns no points and reduces coverage.
- Below 60% available metric weight, label is **INSUFFICIENT DATA**.
- A score of 75+ with at least 60% coverage is **HIGH QUALITY CANDIDATE**, not an automatic buy.
- Negative or non-positive P/E/P/B/EV-EBITDA values do not receive valuation points.
- Financial statement values, corporate actions, one-off items, fiscal years and consolidated/unconsolidated reporting must be checked against audited annual reports and quarterly filings.
- Sector-specific ratios may be unavailable or differently defined by the provider. Never compare banks with industrial firms using the same leverage metrics.

This is an independent research utility, not affiliated with PSX or any listed company. Data may be delayed, incomplete, revised or subject to third-party terms. It is not personalized investment advice.
