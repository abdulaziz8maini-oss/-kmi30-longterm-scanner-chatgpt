# KMI-30 PSX Long-Term Quality Scanner

A static website and scheduled data-refresh workflow for long-term fundamental research of the KMI-30 universe. It is not a trading-signal product.

## Deploy and refresh
1. GitHub Pages serves the static dashboard from the repository root.
2. The GitHub Actions workflow refreshes data once each weekday at 16:15 Pakistan time, after the PSX end-of-day publication window.
3. The dashboard's **Reload snapshot** button reloads the last committed data file; it does not start a new API job.
4. GitHub Actions validates Python syntax, extracts and checks the dashboard JavaScript with Node, runs regression tests, then refreshes the data.

## Data integrations
The refresh script prefers the PSX Lens all-in-one research package at `/v1/stocks/{symbol}/research`. This package is documented to include quote, price history, analytics, financials, dividends, valuation, sector, peers, announcements, liquidity, technicals and data freshness. If the package is unavailable, the script falls back to the individual company, financials, quote and dividend endpoints. The API also documents a bulk compare endpoint and annual/quarterly statement data. All values remain source-derived; missing fields are never filled with guesses.

The API publishes delayed end-of-day data, not live quotes. Its documentation says some balance-sheet lines are not exposed in the API, so ROE, P/B and debt/equity may remain unavailable unless a filing-derived value is supplied. Financial statement records may appear only after the relevant company filing has been ingested. Check important figures against audited annual reports and PSX filings.

## Secondary filing-data source

The refresh job also downloads the public wasayijaz/psx-financials facts CSV once per run. It stores a separate, source-labelled secondary_financials section for each KMI-30 company. Annual facts linked to official PSX filing PDFs and marked admitted_checked or collected_checked are retained for source-linked derived metrics after strict basis, unit, status and source checks. Only a derived metric whose every input is admitted_checked may fill a missing scoring input. Metrics with any collected_checked input remain visible in the company research detail but are excluded from score and coverage. collected_checked is a structural/source check, not independent audit assurance; admitted_checked is a stronger upstream admission tier but still does not replace inspection of the original filing. Existing PSX Lens values are never overwritten, and all available scored metrics contribute proportionally; there is no minimum financial-coverage cutoff for ranking. Each score is normalized over available metric weights and displayed alongside a separate data-confidence label. Annual periods are kept separate from quarterly/interim periods, and consolidated/standalone bases are not mixed. The selected basis is the one with the broadest annual coverage (consolidated wins ties). Each retained fact carries its fiscal year, statement, reported label, unit/currency, upstream verification status, checks, original PSX filing URL/page, publication date and upstream retrieval date. The dashboard shows the latest source-linked facts under each company's Research detail.

The source is a partial dataset, not a complete KMI-30 financial database. Missing symbols and line items remain visible as unavailable; missing line items are never treated as zero. Dataset compilation attribution is to Wasay Ijaz under CC BY 4.0; underlying issuer/PSX filings retain their own rights. If the secondary source is unavailable, the primary PSX Lens refresh still completes and the dashboard reports the secondary-source failure. Verify material facts against the original filing before relying on them.


## Filing-derived fundamental ratios

The refresh job derives a limited set of missing ratios from the supplementary facts dataset only when the underlying records:
- are annual, use one consistent standalone or consolidated basis, and have PKR / PKR-per-share units as applicable;
- carry `admitted_checked` or `collected_checked` status and link directly to an official PSX filing PDF;
- contain all inputs needed for the formula, with no missing line item treated as zero.

Supported calculations include ROE and ROA using average opening/closing equity or assets, current ratio where both current assets and current liabilities are reported, debt/equity using explicitly reported short- and long-term borrowings (not total liabilities), interest coverage using profit before tax plus finance-cost expense, and free-cash-flow ratios where operating cash flow and capital expenditure are both available. Five-year free-cash-flow consistency is only calculated when five consecutive annual pairs exist. Growth rates require four consecutive annual observations for 3Y CAGR or six for 5Y CAGR.

Each derived metric stores its formula, fiscal year(s), exact period-end date, accounting basis, original PSX filing URL, page and source status. A fiscal year is excluded from derivation if its annual facts contain more than one period-end date; same-tier duplicate facts with conflicting values are marked and excluded instead of being resolved by CSV order. Growth and average-balance calculations also require a consistent fiscal year-end month/day across the years used. Material consolidation-perimeter changes are also tracked as company-specific comparability events: for MLCF, the FY2026 acquisition of control of Pioneer Cement blocks FY2026 ROE, ROA and revenue/EPS CAGR from scoring while retaining the sourced calculations for display. The FY2026 acquisition disclosure is linked in the metric warning. Other same-year snapshot metrics such as borrowings/equity remain eligible when their own inputs pass the source checks. Metric provenance lists only the exact input facts used by its formula (for example, ROE cites current-year profit and opening/closing equity, not prior-year profit). The dashboard displays this provenance and data-quality exclusions. `admitted_checked` and `collected_checked` are source-dataset workflow statuses, not an independent audit opinion; collected records in particular may not have passed every supported arithmetic reconciliation. Primary PSX Lens values take precedence and are never overwritten. The facts dataset is partial and may contain separate/consolidated figures that differ; these are not mixed. For example, an issuer's PSX company profile may show standalone headline results while the filing-derived dataset contains consolidated statements. Such differences are not averaged or silently reconciled.

Open Doors' historical Key Financials amounts have no stated units and are not consistently overlapping with the official filing-facts dataset. They remain display-only and are not used to calculate ratios or scores. A missing current-year figure remains missing; no annual report is presumed complete merely because a row exists.

## Shariah and universe controls
The primary universe is the provider's KMI-30 constituents endpoint. If that endpoint returns fewer than 20 constituents, the script uses a clearly labelled fallback list. A fallback list is not a fresh Shariah certification. KMI-30 membership is an index-universe basis only; it is not permanent certification for every future date. The API does not provide an independent Shariah screening decision. Verify the latest official PSX/Meezan screening notice before investing.


## Additional source integrations

The refresh workflow now checks three more public sources, keeping each dataset separate from the PSX Lens scoring inputs:

- **psxdata REST API** (psxdata-api.fastapicloud.dev): checks the KMI-30 index list, market screener fields and company financial-report links. Its documented company fundamentals endpoint is a report-link listing, not a normalized statement API. The service documents a 60-request/minute free limit. Its underlying market data is sourced from PSX, so the library's MIT code licence does not override PSX data-use restrictions.
- **SuperX**: retrieves each company's public financials page and extracts explicit annual table rows only. It is not a documented public API. Page markup may change; failures are recorded per company. Values remain separate from the core score until reporting basis, units and original filing references can be reconciled. SuperX says its prices, indices, sectors and dividends originate from PSX and its other figures from company filings, NCCPL, CDC and SBP.
- **Open Doors for All**: reads the public Key Financials table and retains year, raw values, source text and URL. The page does not state the units for its absolute amounts, so these values must not be compared with PKR amounts from other providers or fed into score calculations until units and accounting basis are verified. Coverage is uneven and some date fields may be anomalous.

### pyPSX.com, Yahoo Finance and Investing.com

The separate pyPSX.com Trading API documents yearly statements (income statement, balance sheet, cash flow, equity and ratios) from 2008 for 342 companies, plus adjusted daily prices and corporate actions. Its API requires a key pair; a free paper key is documented. It is not enabled in the workflow until the owner adds the key ID and secret as GitHub Actions secrets. Do not paste API secrets into chat or commit them to the repository. Once configured, the workflow can add this as another separately labelled source.

Investing.com states that it does not offer a public API, so the scanner does not scrape it. Yahoo Finance has no official public PSX fundamentals API suitable for this workflow; unofficial endpoints can change or omit PSX symbols, so it is not treated as a trusted fundamental source. It may be used only for manual cross-checks where a symbol is actually covered.

### Data-use and source-quality warning

PSX's Data Portal legal notice restricts dissemination, transmission, sale and commercial use of its market-data feed without the relevant PSX rights/licence. PSX website terms also restrict automated spiders/robots and limit public website content use to personal, non-commercial purposes. The GitHub Pages scanner is publicly accessible. Before publicly redistributing PSX-derived quotes, prices, index constituents, volumes or screener fields, obtain permission/licensing from PSX or keep those values private/local. Third-party API/library licences do not automatically grant rights to the underlying PSX data. This scanner keeps provider attribution and provenance, but attribution alone is not a data licence.

No source is silently treated as audited or fully independent: PSXData, SuperX and pyPSX all use PSX-published market data for at least some datasets. Cross-checks are not independent confirmation when they ultimately originate from the same exchange feed. Open Doors and SuperX filing-derived figures still require reconciliation to the original issuer/PSX report. Only the source-linked PSX filing facts described above can fill a missing score input, after the stated structural, basis and unit checks. PSXData screener, Open Doors, SuperX and pyPSX raw payloads remain display-only until their units, accounting basis and source records are independently validated. There is no minimum financial-coverage cutoff for ranking. Scores are normalized over the available verified metrics and shown with a separate data-confidence label.

## Long-term quality model (100 weighted points)

### Non-bank companies
- Profitability (20): ROE, net margin, ROA.
- Growth (20): 5Y revenue/EPS CAGR and five-year EPS consistency when enough history exists; otherwise clearly labelled 3Y CAGR and four-year EPS consistency.
- Balance sheet (20): debt/equity, interest coverage, current ratio.
- Cash flow (15): positive FCF years and FCF/net-income conversion.
- Valuation (15): sector-relative P/E premium/discount where available (absolute P/E fallback), P/B, EV/EBITDA.
- Dividends (10): dividend-paying years, payout ratio and dividend yield.

### Commercial banks — separate peer model
- Profitability (20): ROE, NIM, ROA.
- Growth (20): 5Y revenue/EPS growth when available; otherwise clearly labelled 3Y CAGRs and four-year EPS consistency.
- Capital adequacy / asset quality (20): CAR, infection/NPL ratio, provision coverage.
- Efficiency / deposits (15): cost-to-income, CASA, deposit growth.
- Valuation (15): P/E, P/B, dividend yield.
- Shareholder returns (10): dividend consistency and payout ratio.

Only actual commercial-bank sectors use the bank model. Investment holding companies and securities companies are kept out of both the bank and generic industrial models until a suitable NAV/holding-company peer model is implemented; they remain unranked rather than receiving an unsuitable score. Banks are not scored with industrial debt/equity, current-ratio or FCF assumptions.

## Automatic data-gap audit
Every refresh now records a model-aware coverage audit in `data/market.json`. It shows the coverage distribution, how many companies are eligible for ranking, and metric availability within each scoring model. Bank-only and non-bank-only metrics are counted only where applicable, so an irrelevant missing metric is not treated as a data gap. The dashboard displays the weakest-covered metrics to guide future free-source research. This audit does not infer missing values; every company with at least one scored verified metric can receive a normalized score.

## Score and coverage interpretation
- Metric percentages expressed as fractions by the provider are normalized to percentage points before scoring (for example, 0.0545 yield becomes 5.45%).
- The quality score is normalized over the model weights for which sourced metrics are available. Revenue/EPS growth uses a true 5Y CAGR when six annual observations exist; where only four annual periods are available, the scanner uses a clearly labelled 3Y CAGR and four-year positive-EPS count instead.
- The quality score is normalized over available metric weights. There is no minimum coverage cutoff; companies with limited evidence receive a LIMITED DATA WATCH label and lower data-confidence status.
- Data confidence is STRONG at 70%+, MODERATE at 40–69%, and LIMITED below 40%. Any company below 40% coverage is labelled **LIMITED DATA WATCH**, even if its normalized score is 75+; it remains visible for discovery but must not be treated as a high-quality recommendation or buy signal. A 75+ score can receive **HIGH QUALITY CANDIDATE** only when coverage is at least 40%.
- A missing metric is not the same as a zero metric. Missing values reduce coverage; a sourced metric that fails a threshold can receive zero points while still counting as available.
- Non-positive P/E/P/B/EV-EBITDA values do not receive valuation points.
- Five-year CAGR is only calculated when six annual observations are available (five year-to-year intervals) and every included value is positive. The positive-EPS-years count is separate.

- **Interest coverage is conservative:** it is derived only when the source explicitly reports operating profit / EBIT and finance cost. The scanner does not use profit-before-tax plus finance cost as a substitute, because PBT can include associates, investment income and other non-operating items. If operating profit is not separately available, interest coverage remains missing and reduces coverage rather than being guessed.

## Long-term price context
Recent research-package price bars are used for 30-session return and drawdown. 1Y/5Y returns and 1Y drawdown are calculated only when enough dated observations are actually present. EMA200 is read from the provider's technicals package when local bars are shorter than 200 sessions. Adjusted close is preferred when supplied. A period return is left blank when the history does not cover that period. These technical and performance fields are context only and do not affect the fundamental quality score.

## Sector context
- Cement: gross/EBITDA margins, net debt/EBITDA, capacity utilisation.
- Fertilizer: gross/EBITDA margins and capacity utilisation.
- Oil & gas: production growth, reserve-replacement ratio, lifting cost, margins and leverage.
- Power: receivable days, plant availability, net debt/EBITDA.
- Textiles: margins, inventory days, receivable days.
- Technology: recurring revenue, export revenue, gross margin.

Sector-specific metrics are display-only unless explicitly included in the core score. They are not imputed.

This is an independent research utility, not affiliated with PSX or any listed company. Data may be delayed, incomplete, revised or subject to third-party terms. It is not personalized investment advice.
\n\n## Free PSX daily market-history integration\n\nThe refresh job now calls the public psxdata REST API (no API key) for up to five years of daily OHLCV history for each current KMI-30 company, in addition to its KMI-30 constituents and screener cross-check. The API documents a 60-requests/minute limit; the job makes one history request per company with a delay between requests. It records history availability, observation count, first/last dates and source URL. The scanner uses the returned history for long-term price context when at least 30 observations are returned. Full raw OHLCV bars are retained in the snapshot only when the GitHub repository is private; for a public repository, the raw bars are discarded after calculating context metrics so the full history is not republished in the public JSON. These are **raw, unadjusted** prices: returns and drawdowns can be distorted by dividends, bonus issues and splits, so they are context only and do not affect the fundamental quality score. The psxdata API is an independent open-source wrapper over PSX public data, not an official PSX API; it is not an independent source of the underlying exchange data.\n\nThe psxdata `/stocks/{symbol}/fundamentals` endpoint provides filing links, not normalized historical statement line items. The free integration therefore does not pretend to have obtained full financial statements from that endpoint. Existing source-linked PSX filing facts remain the only secondary inputs allowed to fill missing scoring metrics. Capital Stake and pyPSX authenticated APIs are not enabled because no credentials were supplied.\n\n**Personal-use/privacy note:** this repository currently serves a GitHub Pages dashboard and commits `data/market.json`; if the repository or Pages site is public, its snapshot and any stored market history are publicly viewable even if the owner uses it personally. For genuinely private use, make the repository private and disable public Pages or move the snapshot to a private/local workflow. Personal use does not automatically override source-provider terms or PSX data-use restrictions.

## Technical & risk analysis module

This module is separate from fundamental quality and Shariah screening. It does not alter the long-term fundamental ranking.

### Indicators
- **200 DMA:** simple arithmetic mean of the latest 200 daily closing prices. The displayed distance uses the latest available share price. Fewer than 200 valid closes means the value is unavailable.
- **30-session return:** latest price / price 30 trading sessions earlier − 1. Requires 31 valid price observations.
- **Maximum drawdown:** peak-to-trough decline over the latest 252 observations when available. If fewer observations exist, the dashboard labels the shorter available-history window rather than calling it a full year.
- **Historical volatility:** sample standard deviation of daily percentage returns, annualised by √252, for the latest 30 and 90 sessions. Requires 31 / 91 price observations.
- **Volatility bands:** Low <20%; Moderate 20–35%; High 35–55%; Very High ≥55%.

### Technical score (100 points)
- 200 DMA trend: 35 points. Above the average receives more points; below the average is penalised gradually, not automatically disqualified. A very extended price above the average receives fewer points to avoid rewarding an over-stretched trend.
- 30-session momentum: 25 points. Best points go to positive but moderate returns (0–10%); very strong returns above 20% are capped lower to avoid chasing overbought moves. Negative momentum is penalised progressively.
- Maximum drawdown: 20 points. Smaller peak-to-trough losses receive more points; drawdowns worse than 45% receive only 2 points.
- Volatility: 20 points. Lower annualised volatility receives more points; above 70% receives zero.
- When an indicator is unavailable, its component is excluded and the remaining available component weights are normalised to a 100-point scale. The dashboard displays the available weight beside the score.

### Entry timing labels
- **Favourable:** above 200 DMA, positive but not excessive 30-session momentum, drawdown better than −30%, and low/moderate volatility.
- **Watchlist:** fundamental quality is already marked as a candidate/watchlist, but price is below 200 DMA or recent momentum is negative, without the severe-risk conditions.
- **Caution:** severe drawdown, very high volatility, or materially weak price trend/momentum.
- **Overheated:** more than 20% above 200 DMA and more than 20% positive over 30 sessions.
- **Insufficient history:** no usable technical score can be calculated.

These are research classifications, not buy/sell signals. A technical score never offsets weak earnings, excessive debt, weak cash flow, expensive valuation, or an unverified Shariah status.

### Data limitations and benchmark comparison
The existing free psxdata integration supplies five-year daily OHLCV history for the KMI-30 universe, but its current price-history endpoint returns raw unadjusted closes. The module uses a complete adjusted-close series from the PSX Lens research package when one is available; otherwise it explicitly marks the raw-price basis. Corporate actions may therefore distort raw-price returns, drawdown and volatility. No synthetic adjusted prices are generated. KSE-100 and sector-relative comparisons are left unavailable until reliable, aligned daily benchmark histories can be sourced without paid APIs. The automated refresh continues through the existing GitHub Actions workflow and has no minimum company-coverage gate.
