# Kettlerock Value Stores: Design Specification

**Author:** Fatiha Abisola Okesola · **Version:** 3.8 · **Last updated:** 2026-12-09

> A fictional Canadian value retailer, generated from synthetic data calibrated to public retail benchmarks and the M5 dataset, for one FY2028 planning season told in seven chapters across FP&A and strategic finance.

## Contents

- [1. Project framing](#1-project-framing)
- [2. Glossary (permanent definitions)](#2-glossary-permanent-definitions)
- [3. Company profile](#3-company-profile)
- [4. Unit economics](#4-unit-economics)
- [5. Store network, timeline and markets](#5-store-network-timeline-and-markets)
- [6. Merchandise, pricing and sourcing](#6-merchandise-pricing-and-sourcing)
- [7. Fiscal calendar](#7-fiscal-calendar)
- [8. Accounting policy (management reporting basis)](#8-accounting-policy-management-reporting-basis)
- [9. Planning and version model](#9-planning-and-version-model)
- [10. Forecast methods and information firewall](#10-forecast-methods-and-information-firewall)
- [11. Macro inputs](#11-macro-inputs)
- [12. Basket model and price response](#12-basket-model-and-price-response)
- [13. Working capital, cash and debt](#13-working-capital-cash-and-debt)
- [14. Hidden events](#14-hidden-events)
- [15. Assumptions registry and world parameters](#15-assumptions-registry-and-world-parameters)
- [16. Lineage and data dictionary](#16-lineage-and-data-dictionary)
- [17. Schema: core (first release)](#17-schema-core-first-release)
- [18. Schema: extension modules](#18-schema-extension-modules)
- [19. Generation order](#19-generation-order)
- [20. Reconciliation checks](#20-reconciliation-checks)
- [21. Stage 1 calibration plan](#21-stage-1-calibration-plan)
- [22. Storyline: the FY2028 planning season](#22-storyline-the-fy2028-planning-season)
- [23. Repository structure](#23-repository-structure)

## 1. Project framing

Kettlerock is a controlled strategic finance simulation; every finding describes the simulated company, never a real retailer.

**Official description:** Kettlerock Value Stores is a controlled strategic finance simulation of a fictional Canadian value retailer, calibrated to public retail benchmarks. All company data is synthetic. Findings describe the simulated company, not any real retailer.

**Control statement:** The analyst does not control the realized outcome, but the model designer controls the data-generating process.

**What it demonstrates:** driver-based planning, variance analysis, forecasting and reforecasting, capital allocation, liquidity and covenant management, and scenario judgment on internally consistent data.

**What it does not claim:** any insight into the internal economics of a real company. Public sources only set descriptive patterns and plausible ranges.

**Disclosure in the README:** all data is synthetic; behavioural patterns are informed by the M5 retail dataset (credited per its terms); company-level ranges are benchmarked against public filings of discount retailers; macro history uses real public data.

## 2. Glossary (permanent definitions)

These definitions are fixed; every table, analysis and write-up uses them.

| Term | Definition |
| --- | --- |
| Traffic | Completed customer sales transactions. Kettlerock does not measure store visitors or footfall. |
| Transaction | One completed sales basket at the till. Return-only visits are not transactions. |
| Items | Units sold in sales transactions, before returns. |
| Returns | Units and value returned by customers, recorded separately from transactions. |
| Net units | Items minus units returned. |
| Items per basket (gross items per transaction) | Items ÷ transactions, derived from integer counts; null on days with no transactions. |
| Net items per transaction | Net units ÷ transactions; null on days with no transactions. |
| Average selling price | Net sales ÷ net units; null when net units are zero. |
| Average ticket | Net sales ÷ transactions = net items per transaction × average selling price. |
| Net sales | Gross sales − promotional discounts − markdowns − returns, excluding sales taxes. |
| Comparable store | Assessed by fiscal month: a store is comparable in a month if it has been open at least 13 full fiscal months before it, and neither that month nor the same month a year earlier includes any part of a closure longer than 14 consecutive days, for any reason. Only the affected months are excluded; quarter and year comparable growth sum comparable store-months. |
| Comparable sales growth | Net sales growth of comparable stores against the same fiscal period last year. |
| Cohort | The fiscal year a store opened. |
| Market | A trade area of 1–3 stores (`market_id`), used for local events such as competitor openings. |
| Store contribution | Gross margin − store labour − occupancy − other store costs (four-wall EBITDA). |
| Covenant EBITDA | Adjusted EBITDA after lease payments, no lease add-back (section 8). |
| Net debt | Term loan + revolver − cash; excludes lease liabilities. |
| As-of date | The date a plan version was built; it may use no information from after this date. |
| Landed cost | Supplier cost (imports at the shipment month's USD/CAD rate) × (1 + inbound freight rate + duty and tariff rate). |
| Average cost | Periodic weighted average by item and fiscal month: (opening value + receipts at cost) ÷ (opening units + received units). |
| Cover target | The stock an item should hold at a month end: store stock for every trading store plus a set number of days of next month's forecast demand. |
| Emergency receipt | Stock bought at short notice, at a premium, on a day when stock would otherwise go negative; a modelling simplification reported on its own line. |
| Warm-up period | FY2025: forecasts cannot yet use 13 weeks of history or a prior-year seasonal window, so emergency receipts are reported but excluded from steady-state validation. |
| Cost rounding | An accounting reconciliation adjustment that makes rounded rows tie exactly; shown in the inventory roll-forward and excluded from cost of goods and every margin. |

## 3. Company profile

Kettlerock Value Stores Inc. is a privately owned, private-equity-backed Canadian value retailer with 40 stores and one distribution centre at the end of Q3 FY2027.

- **Business:** everyday consumables, general merchandise and seasonal goods at fixed price points, in neighbourhood plaza stores. The pitch is a quick trip for basics and seasonal items at predictable prices.
- **Industry:** Canadian discount and dollar-store retail. Real competitors in the space include Dollarama, Dollar Tree, Giant Tiger and Walmart in some categories. Kettlerock is a small regional player competing on convenience and seasonal assortment.
- **History:** founded in Ontario in 2009 with 3 stores; 22 stores by 2021, funded from its own cash. In 2022 a fictional mid-market private equity firm bought a majority stake, bringing a professional finance team, a term loan and a formal budget process.
- **Footprint:** 26 stores in Ontario (Greater Toronto Area and Southwestern Ontario), 9 in Quebec (Montreal area), 5 in Atlantic Canada (Nova Scotia, New Brunswick). One leased distribution centre in the Greater Toronto Area.
- **Ownership and goals:** the private equity firm holds a majority stake and the founding family retains a minority. The firm targets 60 stores by FY2030 and a higher EBITDA margin ahead of an exit in FY2029–FY2030; the exit route is not decided.
- **Built-in tensions:** growth versus covenant headroom; protecting price points versus protecting margin; seasonal inventory risk versus seasonal sales.
- **Analyst role:** Analyst, Strategic Finance & Planning, reporting to the Director of Strategic Finance, who reports to the CFO. Works alongside FP&A and partners with merchandising, real estate, supply chain and store operations. Each chapter of the planning season (section 22) is led by a different part of the finance team, and the analyst works in that role's voice.
- **Now:** November 2026. Q3 FY2027 has closed. The team is preparing the Q3 reforecast, reviewing the expansion plan and starting the FY2028 budget.

The profile states the plan, not this year's results. Results come from the generator so they can be discovered in analysis.

## 4. Unit economics

A mature standard store sells about $2.95M a year at about a 19% store contribution; the company runs at about a 10% adjusted EBITDA margin on about $112M of FY2027 budget sales. Values were accepted on 2026-11-07. Origin tags: B = calibrated benchmark, A = authored assumption, O = observed public data, D = derived.

### Store

| Item | Value | Origin |
| --- | --- | --- |
| Selling area | Standard 9,000 sq ft; compact (Atlantic) 6,000 sq ft | A |
| Mature store net sales | Standard ≈ $2.95M/yr; compact ≈ 75% of standard | A, checked against B |
| Ramp-up (share of mature sales) | Year 1: 70%; Year 2: 85%; Year 3: 95%; Year 4+: 100% | A |
| Average ticket | ≈ $11.50 | A, checked against B |
| Items per basket | ≈ 4.3–4.5, derived so the FY2026 base net ticket is $11.50 (net sales per unit sold ≈ $2.58–2.67, depending on the item price mix) | D |
| Transactions per day (mature standard store) | ≈ 705 ($2.95M ÷ 364 days ÷ $11.50) | D |
| Gross margin | ≈ 41% of net sales | B (range) |
| Store labour | ≈ 10.5% of sales (≈ 280 hours/week at maturity: fixed coverage of 2 staff × 70 open hours, plus ≈ 0.028 hours per transaction, at a loaded wage) | A; wage paths O |
| Occupancy (rent, shared mall costs, property tax) | ≈ 8.5% of sales on average; rent per selling sq ft is a regional rate multiplied by a location multiplier and is highest in the GTA | A |
| Other store costs (utilities, repairs, supplies, card fees) | ≈ 3% of sales | A |
| Store contribution (four-wall EBITDA) | ≈ 19% of sales at maturity (41 − 10.5 − 8.5 − 3); lower while stores ramp | D |
| New store capex | ≈ $650K: leasehold improvements $350K, fixtures $230K, IT/POS $70K | A |
| Opening inventory | ≈ $180K (working capital, not capex) | A |
| Pre-opening costs | ≈ $40K, expensed | A |
| Payback hurdle | ≤ 3 years on store contribution | A |
| Remodel | ≈ $250K, about 3 per year; transaction lift of 5% (sealed draw, 2–8%), steady-state, one active lift per store | A |

### Company

| Item | Value | Origin |
| --- | --- | --- |
| FY2027 budget net sales | ≈ $112M | D |
| Distribution centre (DC rent, DC labour, outbound freight) | ≈ 2.5% of sales | A |
| Marketing | ≈ 1.5% of sales | A |
| Head office G&A (including owner's monitoring fee) | ≈ 5% of sales | A |
| Adjusted EBITDA (covenant basis) | ≈ 10% of sales (≈ $11M) | D |
| Maintenance capex | $15K a year per trading store (≈ $0.6M a year at 40 stores; with remodels, ≈ $34K per store) | A |
| Depreciation | Store assets over lease term (≈ 10 years); IT over 3–5 years | A |
| Tax | Authored blended effective tax rate for management planning, ≈ 26.5% | A |

### Capital structure

| Item | Value | Origin |
| --- | --- | --- |
| Term loan | $40M at 2022 close; 5% annual amortization; ≈ $32M today | A |
| Revolving credit facility | $15M limit; drawn seasonally for the holiday inventory build | A |
| Interest | Floating: base rate + 3.75% spread; historical base rate path is real | A, O |
| Leverage covenant | Net debt ÷ covenant EBITDA (last 12 months): ≤ 6.00x from Q4 FY2025, 4.75x from Q4 FY2026, 4.00x from Q4 FY2027, 3.50x from Q4 FY2028; each step-down takes effect at a fiscal year-end test | A |
| Internal headroom policy | At least 0.50x below the covenant | A |
| Minimum liquidity | Cash + undrawn revolver ≥ $5M; minimum operating cash $2M | A |
| Current leverage | Derived from the history (≈ 3.4x at the Q3 FY2027 close in the median of 100 test seeds) | D |

**Design check:** the numbers are set so that reaching 60 stores is possible but tight: after interest, tax, loan amortization and maintenance capex, free cash flow covers new-store capex only if EBITDA grows. Whether it does is the analysis, not the design.

## 5. Store network, timeline and markets

Kettlerock grows from 30 stores at the start of FY2025 to 40 at the end of Q3 FY2027, with 2 Ontario openings still planned for Q4.

| Fiscal year | Opening stores | Openings | Closing stores |
| --- | --- | --- | --- |
| FY2027 to end of Q3 (actual) | 37 | 3 (Atlantic) | 40 |
| FY2027 (budget) | 37 | 5 planned (3 Atlantic, 2 Ontario) | 42 planned |
| FY2026 | 34 | 3 (1 Ontario, 1 Quebec, 1 Atlantic) | 37 |
| FY2025 | 30 | 4 (2 Ontario, 1 Quebec, 1 Atlantic) | 34 |

At the start of FY2025 the 30 stores were 23 in Ontario, 7 in Quebec and none in Atlantic Canada. The two planned Q4 FY2027 openings would bring Ontario to 28 and the company to 42.

The long-range plan (March 2025) targets 60 stores by FY2030, at the end-FY2025 province mix (25 Ontario, 8 Quebec, 1 Atlantic), fixed then and independent of later results:

| Fiscal year | Ontario | Quebec | Atlantic | Openings | Stores at year end |
| --- | --- | --- | --- | --- | --- |
| FY2026 (committed) | 1 | 1 | 1 | 3 | 37 |
| FY2027 | 4 | 1 | 0 | 5 | 42 |
| FY2028 | 5 | 1 | 0 | 6 | 48 |
| FY2029 | 4 | 2 | 0 | 6 | 54 |
| FY2030 | 5 | 1 | 0 | 6 | 60 |
| End of FY2030 | 44 | 14 | 2 | | 60 |

Openings fall in fiscal months 2, 4, 5, 7 and 9 (five a year) or 2, 3, 5, 6, 8 and 9 (six a year), none in the holiday quarter, each a standard store at average size and strength 1.

**Store attributes** (`dim_store`): province, region, location type (urban, suburban, small town), format (standard, compact), selling square feet, open date, remodel dates, lease start and end, rent per sq ft, cohort, `market_id`.

**Markets:** each store belongs to one trade area (`market_id`) of 1–3 stores. Markets are the unit for local events: a competitor opening affects every store in the chosen market (section 14). Market assignment is authored once and fixed.

The 40 stores form 21 markets (22 once Markham opens): dense urban areas hold 2–3 stores per market, small towns are a market of one.

| Region | Stores | Markets | Stores per market |
| --- | --- | --- | --- |
| Greater Toronto Area | 14 | 5 | 3, 3, 3, 3, 2 |
| Southwestern Ontario | 12 | 8 | 2, 2, 2, 2, 1, 1, 1, 1 |
| Montreal area | 9 | 4 | 3, 2, 2, 2 |
| Atlantic Canada | 5 | 4 | Halifax 2; three single-store towns |
| Total | 40 | 21 |  |

Two Ontario stores are planned for Q4 FY2027. One joins GTA-5 in Vaughan; the second establishes the new GTA-6 market in Markham, so every market keeps one to three stores. Sales transfer between stores in the same market (cannibalization) is not modelled in the first release.

**Comparable rule:** a store enters the comparable base after 13 full fiscal months; periods with a remodel closure over two weeks are excluded.

## 6. Merchandise, pricing and sourcing

About 180 items sit on eight fixed price points across three categories; prices change only by moving an item to another price point.

**Price points:** $1.25, $1.50, $2.00, $2.50, $3.00, $4.00, $5.00, $6.00.

| Category | Departments | Share of sales (approx.) | Product margin before shrink and markdowns (approx.) |
| --- | --- | --- | --- |
| Consumables | Snacks and confectionery; cleaning and paper; personal care | 45% | 37% |
| General merchandise | Kitchen and home; party and stationery; toys and crafts | 40% | 49% |
| Seasonal | Halloween; Christmas; Easter/spring; summer; back-to-school | 15% | 52% |

The weighted product margin is about 44%. Shrink (about 1.5% of net sales) and markdowns (about 1.5%) bring gross margin to about 41% (section 4).

**Seasonal windows:** seasonal items sell only inside their window. Unsold seasonal stock at the end of a window is marked down or written off.

**Sourcing:** about half of cost of goods at landed cost is imported (45–52%, against Dollarama's 46–48% of purchase volume), bought in US dollars and received through the distribution centre; the rest is domestic and bought in Canadian dollars. Imports convert at the real historical CAD/USD rate during the actual period. Tariffs and FX hedging are extensions.

## 7. Fiscal calendar

The fiscal year ends on the Saturday closest to January 31, with 4-5-4 week quarters; FY2027 Q3 closed on October 31, 2026.

| Fiscal year | Starts | Ends | Weeks |
| --- | --- | --- | --- |
| FY2029 | Sun Jan 30, 2028 | Sat Feb 3, 2029 | 53 |
| FY2028 | Sun Jan 31, 2027 | Sat Jan 29, 2028 | 52 |
| FY2027 | Sun Feb 1, 2026 | Sat Jan 30, 2027 | 52 |
| FY2026 | Sun Feb 2, 2025 | Sat Jan 31, 2026 | 52 |
| FY2025 | Sun Feb 4, 2024 | Sat Feb 1, 2025 | 52 |

- Weeks run Sunday to Saturday. Each quarter is 13 weeks: fiscal months of 4, 5 and 4 weeks.
- FY2027 quarter ends: Q1 May 2, 2026; Q2 August 1, 2026; Q3 October 31, 2026.
- Years are named by the calendar year they end in.
- FY2029 is a 53-week year inside the long-range plan horizon; growth targets for it must adjust for the extra week.
- Holidays and store closures are province-specific (`dim_holiday`), as set out below.

**Store closures.** Stores close on the retail closing days set by provincial law. Ontario stores close on all nine days in the Retail Business Holidays Act, including stores in the City of Toronto, where the Act does not apply: closing them is company policy. New Brunswick stores open on Sundays under local exemptions to the Days of Rest Act (authored).

| Day | Ontario | Quebec | Nova Scotia | New Brunswick |
| --- | --- | --- | --- | --- |
| New Year's Day | Closed | Closed | Closed | Closed |
| Family Day / Heritage Day (third Monday of February) | Closed | Open | Closed | Closed |
| Good Friday | Closed | Open | Closed | Closed |
| Easter Sunday | Closed | Closed | Closed | Open |
| Victoria Day | Closed | Open | Open | Closed |
| Saint-Jean-Baptiste Day (June 24) | Open | Closed | Open | Open |
| Canada Day | Closed | Closed | Closed | Closed |
| New Brunswick Day (first Monday of August) | Open | Open | Open | Closed |
| Labour Day | Closed | Closed | Closed | Closed |
| Thanksgiving Day | Closed | Open | Closed | Closed |
| Remembrance Day | Open | Open | Closed | Closed |
| Christmas Eve | Reduced hours | Reduced hours | Reduced hours | Reduced hours |
| Christmas Day | Closed | Closed | Closed | Closed |
| Boxing Day | Open | Reduced hours (opens 1 p.m.) | Closed | Closed |
| New Year's Eve | Reduced hours | Reduced hours | Reduced hours | Reduced hours |

- **Closed:** no transactions.
- **Reduced hours:** traffic is an authored share of a normal day. Christmas Eve and New Year's Eve close at 5 p.m. (required in Quebec, company policy elsewhere).
- **Recaptured demand:** an authored share (40–70%) of a closed day's expected sales moves to the neighbouring open days.
- **Legal basis:** Ontario, Retail Business Holidays Act; Quebec, Act respecting hours and days of admission to commercial establishments and its regulation; Nova Scotia, Retail Business Designated Day Closing Act and Remembrance Day Act; New Brunswick, Days of Rest Act. Each has a row in `benchmark_sources.csv`.

## 8. Accounting policy (management reporting basis)

Kettlerock reports on an internal management basis in CAD, with lease payments as operating expenses and covenant EBITDA calculated after rent.

**Lease convention:** Kettlerock uses an internal management-reporting convention in which lease payments are shown as operating expenses. Statutory IFRS/ASPE accounting and lease-accounting differences are outside scope.

**Revenue:** gross sales at ticket price − promotional discounts − markdowns − returns = net sales. Sales taxes (HST, GST, QST) are excluded.

**Cost of goods (COGS):** landed cost of units sold + shrink + inventory write-downs − supplier rebates and allowances. Landed cost = supplier cost (imports at the exchange rate on the shipment date) + inbound freight + duty and tariffs; inventory is carried at landed cost. Supplier rebates reduce COGS when earned and are not deducted from inventory; they are 1% of pre-rebate COGS.

**Inventory costing:** periodic weighted average cost by item and fiscal month, including goods in transit. Units sold, returned, shrunk and written off in a month are all costed at that month's average; returns are booked on the day of sale, so they reverse at their original cost. Costs are kept to $0.0001. When an item's stock reaches zero, any value left by rounding goes to a separate cost rounding adjustment, which is not part of COGS.

| Margin level | Definition |
| --- | --- |
| Gross margin | Net sales − COGS |
| Store contribution (four-wall EBITDA) | Gross margin − store labour − occupancy − other store costs |
| Adjusted EBITDA | Store contribution − distribution − marketing − head office; excludes pre-opening costs and one-off items, shown separately |
| Operating income | Adjusted EBITDA − pre-opening and one-offs − depreciation |
| Net income | Operating income − interest ± FX transaction gains and losses − tax |

**Covenant definitions:**

- Covenant EBITDA = adjusted EBITDA on this basis: after lease payments, with no lease add-back, summed over the 12 fiscal months ending at the test month. It keeps inventory write-downs (seasonal misses included), emergency-receipt premiums, shrink, rebates, the owner's monitoring fee and the cost of any hidden event; nothing is added back as unusual, and there is no pro forma run-rate for new stores.
- Pre-opening costs and one-off items sit below adjusted EBITDA in the P&L, so they are outside covenant EBITDA by definition, not by omission.
- Net debt = closing term loan + closing revolver − closing cash. No lease liabilities.
- Leverage = net debt ÷ covenant EBITDA; tested at each fiscal quarter end from Q4 FY2025, the first quarter with 12 months of history, and monitored monthly from then, against the covenant in force: 6.00x from Q4 FY2025, 4.75x from Q4 FY2026, 4.00x from Q4 FY2027 and the long-run 3.50x from Q4 FY2028. The loan closed in November 2022 against a smaller, younger store base, so the early tests allow for the ramp-up of stores opened since; each step-down takes effect at a fiscal year-end test, once the improved operating year is fully reflected in covenant EBITDA, never part-way through a year. The internal headroom policy is 0.50x below the covenant in force. If covenant EBITDA is zero or negative, leverage is not meaningful and the covenant is treated as failed, requiring lender review.

**Other policy choices:**

- Distribution costs sit below gross margin, not in COGS.
- Tax uses an authored blended effective tax rate (26.5%) for management planning; provincial allocation and tax rules are not modelled. Each month's tax = 26.5% × max(0, year-to-date pre-tax income) − tax already booked in the fiscal year, so annual tax = 26.5% × max(0, fiscal-year pre-tax income). A month in which year-to-date income falls carries a tax reversal, a refund assumption shown as a tax cash inflow. Tax is paid or refunded in the month, so there is no tax balance, and no loss carries forward between fiscal years.
- Pre-opening costs ($40K a store) are expensed in the fiscal month before opening and excluded from adjusted EBITDA.
- Capital spending is held as construction in progress until the asset is in service (a new store on its opening date, a remodel on its reopening date); depreciation is straight line from the fiscal month containing the in-service date, and fully depreciated assets are retired.
- Equity is set once in the opening balance sheet at 2024-02-04 and then rolls forward: + net income − distributions (none while the term loan is outstanding) − the inventory cost-rounding adjustment.

**Foreign exchange:** Kettlerock has no foreign subsidiaries, so there is no translation adjustment. Imports are recorded at the exchange rate on the shipment date, and that rate is built into landed cost, so the real currency effect on product cost flows into gross margin. Any difference between the shipment-date rate and the rate when the balance is paid is an FX transaction gain or loss, reported below operating income and excluded from adjusted EBITDA.

## 9. Planning and version model

Seven planning versions sit beside the actuals; the generator builds five, and the analyst builds the Q3 FY2027 forecast and the FY2028 plan.

| Version | Type | Case | As-of date | Actuals through | Built by | Status |
| --- | --- | --- | --- | --- | --- | --- |
| ACT | Actual | — | Rolling | Q3 FY2027 | Generator | — |
| LRP\_2025 | Long-range plan FY2026–FY2030 | Base | Mar 2025 | FY2025 | Generator (board plan to 60 stores) | Generated planning case |
| BUD\_FY2026 | Budget | Base | Jan 2025 | Q3 FY2025 + estimate | Generator | Generated planning case |
| BUD\_FY2027 | Budget | Base | Jan 2026 | Q3 FY2026 + estimate | Generator | Generated planning case |
| FCST\_FY2027\_Q1 | Forecast (3 + 9) | Base | May 2026 | Q1 FY2027 | Generator (as FP&A) | Superseded |
| FCST\_FY2027\_Q2 | Forecast (6 + 6) | Base | Aug 2026 | Q2 FY2027 | Generator (as FP&A) | Current |
| FCST\_FY2027\_Q3 | Forecast (9 + 3) | Base | Nov 2026 | Q3 FY2027 | Analyst | Deliverable |
| PLAN\_FY2028 | Plan | Base, Upside, Downside | Nov 2026 (draft started after the Q3 close) | Q3 FY2027, plus the Q3 forecast for Q4 | Analyst | Deliverable |

**Status:** "Generated planning case" means the generator produced the version under the planning rules in section 10 from the information available on its as-of date. It does not mean management approved it or that it clears the covenant; no covenant remedy is built into any generated version, and a version can show a projected breach.

**Version fields** (`dim_scenario`): `scenario_id`, `scenario_type`, `scenario_case`, `planning_cycle`, `as_of_date`, `actuals_through`, `version_status`, `assumption_set_id`, `prepared_by`.

Each version links to one assumption set in the registry (section 15), so every planned number traces to the assumptions behind it.

## 10. Forecast methods and information firewall

Every plan version is built by a stated method from information available on its as-of date only. No generated version carries an explicit optimism or pessimism parameter; the growth rates, opening plans and macro assumptions each one embeds are judgements, recorded in its assumption set. Forecast error may reflect unavailable information, stochastic variation, model limitations, or inaccurate assumptions. The information firewall prevents future-data leakage.

| Version | Method |
| --- | --- |
| Budgets | Driver-based monthly plan by store. Transactions and ticket = the normalised base-year store-month × (1 + comparable growth), × the public ramp ratio for stores under three years old; stores without a fully traded base month follow the public curve at strength 1. Comparable growth is calendar-adjusted from matched store-days (same store, same fiscal day of year, a full open day in both years, stores past three years), transactions and ticket separately, with at least two full quarters observed; otherwise the public rates (1.5% transactions, 2.0% ticket) as a recorded fallback. The base year is normalised for closures and remodel lifts (observed after three full months, otherwise the 5% planning lift); hidden events stay in it. Category mix, gross-to-net and cost-of-goods rates from the latest same actual month, cost lines × a landed-cost index at the supplier costs in effect and the FX outlook. The rest of the current year is estimated by the same method at the observed rate, or, without an earlier year (FY2026 budget), from the public curve scaled to the year-to-date level |
| Long-range plan | The same method at company level with the public rates, the 3, 5, 6, 6, 6 opening schedule by province (section 5), new stores at strength 1, and a remodel at each lease renewal. Head office and the fixed part of distribution step up with the estate: each is planned per trading store-day, at the FY2026 base-world total divided by FY2026 base-world trading store-days, indexed by Canada CPI, so FY2026 reproduces the base-world amounts. The per-unit distribution rate is not scaled. Budgets and forecasts keep the company totals, as the actuals do |
| Q1 and Q2 forecasts (generated as FP&A) | Actual months carried unchanged + a driver-based forecast for the remaining months. Each remaining month = last year's store-month × (1 + g), g = w × year-to-date comparable growth + (1 − w) × the budget's growth, w = months of actuals ÷ 12 (Q1 forecast 0.25, Q2 forecast 0.50), for transactions and ticket separately; blending growth rates, never levels, so no month is grown twice. The rule is fixed before generation and recorded in the registry. Seasonality follows last year's actual months. Cost and gross-to-net rates are last year's same-month rates × this year's year-to-date rate over last year's for the same months, except markdowns and inventory write-downs, which take last year's same-month rate unscaled. This is a seasonal comparability rule: these lines are lumpy, so a year-to-date ratio says nothing about the rest of the year. It is not a claim that last year's events repeat. Openings follow the schedule known on the as-of date |
| Q3 forecast and FY2028 plan (analyst) | Analyst's choice. A comparison of run-rate and driver-based methods is part of the analysis |

**Information firewall:**

1. A forecast builder receives one frozen snapshot: actuals through its actuals-through date, supplier-cost changes in effect on its as-of date, the openings and remodels committed by then (12 months before the first day of their fiscal month), leases as they stood on that date, macro data published by then, and its own dated assumption set.
2. It never receives sealed world parameters, the events log, or future actuals.
3. Forward macro inputs come from the outlook available on the as-of date (section 11), not from later realized values.
4. **Firewall test:** after building each version, the generator changes every actual after its actuals-through date, every cost change after its as-of date, every store not yet committed and the renewed rent of every lease renewed later, and rebuilds. If the version changes, the build fails.
5. No explicit optimism or pessimism parameter exists in the generated versions.
6. No generated version includes a covenant remedy (equity cure, waiver, amendment or cost action). Where a version's own numbers project a breach, the breach stays in it; the status "Generated planning case" (section 9) records that the version was produced by these rules, not approved or covenant-cleared.

## 11. Macro inputs

Real historical macro data drives the actual period; every plan uses forward assumptions as they stood on its as-of date.

| Input | Actual period (Feb 2024 – Oct 2026) | Plan versions |
| --- | --- | --- |
| CAD/USD exchange rate | Real historical rates (Bank of Canada), tag O | Held flat at the latest monthly average published before the as-of date: Kettlerock's authored assumption, tag A (the Bank does not forecast exchange rates) |
| Base interest rate | Real historical path, tag O | Prime held flat at the overnight target on the as-of date + 2.20: authored, tag A (the Bank publishes no rate path) |
| Consumer price inflation | Real historical CPI (Statistics Canada), tag O, visible 21 days after its month ends | The reported quarterly anchor rates of the latest Monetary Policy Report published by the as-of date, interpolated monthly from the last observed rate; 2.0% beyond the report's horizon, Kettlerock's extrapolation anchored to the Bank's target; national rate for each province. Calendar-year averages are checked against the report's annual projections |
| Provincial minimum wages | Real published rates and announced increases, tag O | Increases effective within 6 months of the as-of date known; later ones on the anniversary of the last known one at projected CPI, authored |

- FY2028 planning carries three macro paths (base, upside, downside), each recorded in the registry.
- Historical data is never presented as if it were known before it happened: the FY2027 budget, set on 2026-01-15, uses the October 2025 Monetary Policy Report, the latest published by then, not the January 2026 report or rates realized later. The reports used: October 2024 (FY2026 budget), January 2025 (long-range plan), October 2025 (FY2027 budget), April 2026 (Q1 forecast), July 2026 (Q2 forecast).
- `fact_macro_month` tags every value observed, outlook (a published forward value) or authored, with its as-of date and source.
- Every observed series has a row in the benchmark source register (section 21), referenced from the data dictionary by source\_id.

**Affordability and trade-down:** low-income affordability pressure is a public driver derived from real data: the 12-month change in provincial all-items CPI minus the 12-month change in the provincial general minimum wage. Minimum wage growth stands in for the pay of Kettlerock's lower-income customers, not for overall household income. How strongly transactions respond to that pressure is a sealed coefficient (MAC-10). Interest rates affect interest expense directly and customer demand only through this channel. Elections, recessions and other external shocks are never invented in the actual period; they are tested as forward scenarios in the FY2028 plan.

## 12. Basket model and price response

One daily basket-generation process per store produces transactions, items, category mix, prices, discounts and net sales together, so they reconcile by construction. It generates daily aggregate transactions and basket characteristics, not individual baskets.

**Basket model (per store, per day):**

1. Take integer transactions per store-day from the traffic model (section 19), including any qualifying category-wide price effect.
2. Compute expected units for each bucket: transactions × units sold per transaction × the bucket's within-month share. Buckets are consumables, general merchandise, and each seasonal window at full price and in clearance. Units sold per transaction follow the ticket growth path (GR-02) and are derived so the FY2026 base net ticket is $11.50. Category seasonality sets within-month shares only and never multiplies total demand, which reaches the store once, through transactions.
3. Apply each item's price-response multiplier to its expected units (1 throughout the history, because price points did not change).
4. Draw the day's items (integer units sold) around the sum of the buckets' expected units, then allocate them across buckets by a multinomial draw on expected units × weekly category drift, so the buckets always sum exactly to items.
5. Allocate each bucket's units across its items by a multinomial draw on item popularity. Seasonal items sell only in their window (full price) and its clearance period (clearance price).
6. Draw returned units per unit sold, value every item and day in whole cents (gross sales, discounts on full-price units, markdowns on clearance units, returns at the price paid) and derive net sales.
7. Publish category-day and item-week totals as sums of the same item-day cents, so every reconciliation holds exactly. Items per basket and average selling price are derived from integer counts, never multiplied out and rounded.

**Price response rule:**

- **Sequence:** baseline demand by item → each item's price-response multiplier → resulting expected units aggregated to category totals → integer category units → category mix and items per basket derived. Only qualifying category-wide changes separately affect transactions, in the traffic step. Each effect is applied once, so nothing is double-counted.
- **Where it applies:** price changes happen only at item level, by moving an item to a different price point (`fact_price_change`).
- **Sensitivity:** each item's response is drawn from its category's authored range, then scaled by a store multiplier by location type.
- **Grain:** expected item demand is computed daily inside the generator; item results are stored weekly, and the daily store-category table carries the integer category outcome.
- **Transactions:** a category-wide price change above an authored threshold has a smaller authored effect on transactions.
- **Not modelled in the first release:** substitution between items. A lost sale on one item does not move to another. Substitution belongs to the pricing extension.
- **Ranges and values:** the authored ranges are recorded in `ref_assumptions`; the values actually drawn are sealed (section 15B). None come from M5. Price response is stress-tested in scenarios.

## 13. Working capital, cash and debt

The core models monthly inventory by category with a seasonal build and simple payables, so revolver borrowing peaks before the holiday season and covenant headroom is tightest where it would be in real life.

**Inventory (monthly, at landed cost, by category):**

- Valued at landed cost (supplier cost at the shipment month's exchange rate + inbound freight + duty and tariffs). Roll-forward: opening + receipts at landed cost − landed cost of units sold − shrink − write-downs − cost rounding = closing. Supplier rebates go to COGS, not inventory (section 8).
- One company-wide ledger per item (stores and distribution centre pooled), run day by day. Each day: opening stock, scheduled receipts, an emergency receipt for any shortfall, sales, returns. Shrink is booked at month end in units (a calibrated unit rate on net units sold), capped at the pre-shrink closing stock. Unsold seasonal stock is written off at the end of its clearance period.
- **Forecasts** use only what a buyer knows on the order date. Regular items: the last 13 complete weeks of observed net units sold, divided by the public plan for those weeks, projected onto the plan for the delivery period; item shares from the same 13 weeks. Seasonal windows: last year's same window, scaled by the change in the plan (store count and ramp-up). Without that history, the public plan itself (store strength 1, no growth, no events), split across items by the item mix management knows from trading before FY2025. Forecasts read sales, never receipts.
- **Receipts:** domestic goods are ordered at the start of each fiscal month and delivered weekly; imports are ordered 13 weeks before their arrival month and ship 5 weeks before it; both order up to the forecast plus a cover target, less stock on hand and on order. Seasonal goods are bought once per window at forecast + 5%: holiday goods (Halloween, Christmas) ordered 23 weeks before the window, shipped at 15, arriving at 10; other seasonal goods arriving 6 weeks ahead (an authored operational assumption). Imported goods enter inventory at shipment and are shown as in-transit until they reach the distribution centre.
- **Emergency receipts:** because sales are generated before inventory and never limited by stock in the core release, any shortfall is met the same day at landed cost + 10% and reported on its own line. FY2025 is a forecast warm-up period, reported separately from steady-state validation; its emergency receipts stay in inventory, COGS and cash.
- **Store stock:** each store's $180K opening inventory is a one-time receipt in the month before it opens, then a persistent target stock level replenished by normal orders; it is never added again, and it is recorded separately by store for opening economics.

**Payables:** domestic suppliers, and emergency receipts, are paid 30 days after delivery. Imports are paid 30% as a deposit when the order is placed, at the order month's exchange rate, and 70% at shipment, at the shipment month's rate; ownership transfers at shipment. Deposits are held as a current asset until shipment. Inbound freight and duty are due 30 days after arrival at the distribution centre, on their own payable line. All terms are authored and recorded in the registry.

**Returned units** go back to the store's sellable stock, are resold from the store, never travel back through the distribution centre, and reduce the next replenishment through the inventory ledger. The same assumption makes net units the driver of variable distribution cost.

**Cash flow (monthly):** adjusted EBITDA − pre-opening costs − cash one-off costs (none generated in the core release; the line is kept for later use) − change in net working capital (inventory including in-transit + supplier deposits − supplier payables − freight and duty payables) + FX transaction gains − capex − interest − tax paid + tax reversals − term loan amortization = change in cash before revolver.

**Revolver rule:** at each month end, draw the smaller of the amount needed to bring cash to $2M and the undrawn limit; cash above $2M repays the revolver until it is zero, then builds up. There is no sweep to the term loan. Cash below $2M with the revolver fully drawn is reported as a liquidity shortfall, as is liquidity (cash + undrawn revolver) below $5M.

**Timing:** sales are collected the day they are made (no receivables); store, distribution, marketing, head office and pre-opening costs are paid in the month they are incurred; supplier rebates are received in cash in the month they are earned; capex is paid when spent; interest is an operating cash flow. Domestic and emergency receipts are paid 30 days after delivery; import deposits at order and balances at shipment; freight and duty 30 days after arrival, accrued from shipment, when the goods are owned. Freight and duty on shipments made before the history are valued at the opening cost. Depreciation before the history counts calendar months to January 2024, with 1–3 February 2024 included in January.

**Interest:** each facility's balance at the start of the fiscal month × the daily prime rate + 3.75%, summed over the month's days ÷ 365; no commitment fee.

**Term loan:** $40M drawn on 2022-11-30 (authored date); $500K repaid on the last day of each fiscal quarter from Q4 FY2023, so $37.5M at the start of FY2025 and $32.0M at the Q3 FY2027 close.

**Covenant:** leverage recalculated each month for monitoring and tested at quarter ends (section 8).

**Opening position (2024-02-04):** cash $2M; revolver zero; term loan $37.5M; inventory and supplier deposits from the opening inventory position; payables for receipts still within terms, including four weekly domestic deliveries on the Sundays before the history, each a quarter of the public start-up forecast of domestic non-seasonal units for the 28 days before it, at the opening cost (no generated sales enter the opening balance sheet); and fixed assets on a modelled opening basis, built from each store's opening capex, remodels at past lease renewals and maintenance, depreciated to that date. Opening equity = opening assets − opening liabilities, the only balancing figure in the model, labelled modelled opening book equity. The model does not reconstruct a full acquisition-accounting balance sheet and carries no acquisition goodwill, so for a buyout-funded business this figure is negative. Because the years before FY2025 are not generated, the opening assets, the opening debt schedule and the January 2024 exchange rate used for opening deposits are modelling assumptions, not reconstructed historical facts.

The inventory and purchasing extension later replaces the simplified receipts rule with item-level replenishment and purchase orders, and must reconcile to these monthly balances.

## 14. Hidden events

The generator draws a few events per seed from an authored menu and records them in a sealed log, opened only after the analysis is finished.

| Event | Scope rule | Effect | Recovery |
| --- | --- | --- | --- |
| Competitor opening | Pick one `market_id` at random; affects every store in it | Transactions fall by an authored range | Declines in a straight line over 6–12 months to a permanent loss of half the initial size (a 10% loss ends at 5%) |
| Local demand shock | One store or one market | Transactions up or down by an authored range | 8–26 weeks, easing back in a straight line over the final 4 weeks |
| Seasonal sell-through miss | One seasonal window, all stores | Lower seasonal units; higher markdowns and write-downs | Ends with the window |
| Supplier cost increase | One department | Higher supplier cost from an effective date, written to fact\_cost\_history | Permanent |
| Freight cost spike | Imported goods (the exchange rate follows real history and is never an event) | Higher landed cost for a period | 8–20 weeks, then back to normal |
| Store disruption | One store | Closed for 3–30 days | Ends on reopening |

**Sealed log fields:** event ID, type, start date, end date, affected stores or categories, magnitude, recovery profile.

**Event rules:**

- **Number and types:** 4–6 events per seed. Every seed has one competitor opening and one supplier cost increase; the remaining events take types drawn without replacement from the other four.
- **Timing:** events start on a Sunday (a seasonal sell-through miss starts with its seasonal window) between the start of FY2025 and eight weeks before the Q3 FY2027 close, with at least one starting in each of FY2025, FY2026 and FY2027. An event may still be running at the Q3 close.
- **Severe events:** competitor opening, supplier cost increase, freight cost spike and seasonal sell-through miss. Only one severe event occupies the calendar at a time. A competitor opening occupies its recovery period, a freight spike its duration, a seasonal miss its window, and a supplier cost increase its first 13 weeks: the cost change is permanent, but a later severe event may start after week 13.
- **Spacing:** no store carries two store- or market-level events at once; no two events in the same market within 12 months; at most two events start in any fiscal quarter. Company-wide events have no market but count toward the quarterly and occupancy limits.
- **Validation:** candidate schedules are drawn from the advancing seeded random stream and rejected if they break a rule; the draw fails after 10,000 rejected candidates, so every valid result is reproducible from the seed.

The event menu, ranges and timing rules are authored; the draw is random. Results are presented as a diagnostic exercise, not independent discovery.

## 15. Assumptions registry and world parameters

Two stores of numbers are kept apart: what management believed when planning (visible) and how the simulated world actually behaves (partly sealed); every variance comes from the gap between them.

**A. Planning assumptions (`ref_assumptions`, visible)** — one row per assumption:

| Field | Content |
| --- | --- |
| assumption\_id, name | Identifier and short name |
| value, unit | The number and its unit |
| scope | Company, province, market, store, category or item |
| effective\_from, effective\_to | Dates it applies |
| assumption\_set\_id | The plan version it belongs to |
| origin | Calibrated, authored, observed, or management plan |
| source | source\_id from the benchmark source register (section 21), or "authored" |
| rationale | One line on why |
| confidence | High, medium or low |
| used\_by | Model component that reads it |

**B. World parameters (`sealed_world_parameters`):**

- Visible structural parameters: ramp curve, price point list, cost structure, calendar, store attributes.
- Sealed until analysis ends: the random draws for each seed, the price response values actually used, and the events log.
- **Seed commitment:** a 256-bit random seed is generated outside the repository and drives every sealed draw. The seed and the sealed file stay private during the season. Before any trading history is built, a commitment manifest is published with a separate SHA-256 hash of the exact canonical bytes of each file, the Git commit of the calibration and specification they were drawn from, and the engine version. Canonical bytes are UTF-8, rows sorted by parameter ID, values at a fixed number of decimal places, `\n` line endings and no timestamps. The engine builds history only when the seed and sealed file match their published hashes and the seed reproduces the sealed file exactly under the current inputs; no public output contains a sealed parameter ID or sealed value. A sealed file is never overwritten: a correction adds a new commitment to `commitments.csv`, with the reason the earlier one was replaced. After the analysis, both files are released, so anyone can recompute the hashes and regenerate the world.

## 16. Lineage and data dictionary

Every column in every published table has a dictionary entry (`ref_data_dictionary`, authored in `config/structure/data_dictionary.csv`) with its position, data type (text, integer, decimal or date), scale (fixed decimal places), whether it may be empty, unit, the table's grain, a definition and one origin tag. The dictionary is not only documentation: the canonical writer serializes every column from it (section 23), and the PostgreSQL definitions must agree with it on type, scale and nullability.

| Tag | Meaning | Example |
| --- | --- | --- |
| R | Business rule | Closing inventory = opening + receipts − landed cost of units sold − shrink − write-downs |
| B | Calibrated benchmark | Gross margin range |
| O | Observed public data | CAD/USD rate, base interest rate, CPI, minimum wages |
| A | Authored assumption | Ramp curve, price response, remodel lift |
| S | Stochastic draw | Daily noise, store level factor |
| E | Hidden event | Competitor opening in one market |
| D | Derived calculation | Average ticket = net sales ÷ transactions |

Tagging is at column level in the dictionary, not on every row. A column takes the tag of the last step that produced its values: transactions are S (a Poisson draw), net sales D (gross sales less discounts, markdowns and returns), landed cost R, CPI O. Columns tagged B or O carry a source\_id that points to the benchmark source register (section 21), or `row` when the table holds its own source\_id column. The dictionary covers every table published in `data/`, including empty tables and the release report; the manifest's columns are documented in `data/README.md`, and the validation records stay outside `data/` as engineering evidence.

## 17. Schema: core (first release)

The first release has 9 dimension tables, 13 fact tables and 4 reference or sealed tables, enough for chapters 0, 1, 2, 4 and 6 of the storyline; chapter 3 adds the seasonal buying extension and chapter 5 adds western cost inputs.

### Dimension tables

| Table | One row per | Key contents |
| --- | --- | --- |
| `dim_date` | Day | Fiscal year, quarter, 4-5-4 month, week, day of week, 53-week flag, season windows |
| `dim_holiday` | Holiday × province | Date, province, name, trading status (closed, reduced hours, open), legal basis |
| `dim_store` | Store | Province, region, location type, format, sq ft, open date, remodel dates, lease terms, rent per sq ft, cohort, `market_id` |
| `dim_market` | Market | `market_id`, region, stores in market |
| `dim_product` | Item (≈ 180) | Category, department, price point, base unit cost (changes in fact\_cost\_history), import flag and currency, seasonal window, launch and discontinue dates |
| `dim_scenario` | Version | Fields in section 9 |
| `dim_account` | Account | Chart of accounts with the section 8 hierarchy |
| `dim_capex_project` | Version × project (project IDs repeat across versions) | Type (new store, remodel, maintenance), linked store, standard cost (new store and remodel), total spend and first and last spend months published for the version, in-service date (actual in the actuals, planned in a plan) |
| `dim_debt_facility` | Facility | Term loan and revolver: limit, spread, amortization, covenant terms |

### Fact tables

| Table | One row per | Key contents |
| --- | --- | --- |
| `fact_traffic_day` | Store × day, every day from the store's opening (or the start of FY2025) to the Q3 FY2027 close, closed days included | Trading status (open, reduced hours, holiday closure, remodel closure, unplanned closure); integer transactions, zero on closed days; items and items per basket (added with category sales); return-only visits excluded |
| `fact_sales_category_day` | Store × category × day | Integer units sold, units returned and net units; gross sales, discounts, markdowns, returns value, net sales; landed cost of units sold and product margin (net sales − landed cost of units sold). Shrink, write-downs and rebates are company-level, in fact_inventory_month |
| `fact_sales_item_week` | Store × item × fiscal week in which the item was on sale at the store | Integer units sold, units returned and net units; gross sales, discounts, markdowns, returns value, net sales; average selling price (net sales ÷ net units, null when net units are zero); landed cost of units sold; sums to category-week |
| `fact_price_change` | Item × effective date | Old and new price point, scope (all stores or listed stores), listed stores. Empty in the core history: no price point changed |
| `fact_cost_history` | Item × effective date | Supplier cost and currency, inbound freight rate, duty and tariff rate, reason (opening cost, supplier cost change, freight rate change); landed unit cost derived at the shipment month's exchange rate |
| `fact_macro_month` | Calendar month × series × geography × version | CAD/USD, prime rate, CPI, minimum wages, each with as-of date, value type (observed, outlook, authored) and source |
| `fact_store_cost_month` | Store × month × account | Labour hours, wage rate, labour cost, occupancy, other store costs |
| `fact_company_cost_month` | Cost centre × month × account | Distribution, marketing, head office, pre-opening |
| `fact_inventory_month` | Category × month × version | Opening, receipts (of which emergency receipts), landed cost of units sold, shrink, write-downs, cost rounding, closing (of which in-transit), supplier rebates, cost of goods; at landed cost, to $0.0001 |
| `fact_capex_month` | Project × month × version | Planned and actual spend |
| `fact_driver_plan` | Entity × month × driver × version | Store transactions, ticket and labour hours; company transactions, ticket, stores trading, openings and comparable growth; category net-sales share and cost-of-goods rate |
| `fact_pnl_month` | Entity × month × account × version | All P&L versions |
| `fact_cash_debt_month` | Month × version | Balance sheet (cash, inventory, supplier deposits, construction in progress, net fixed assets, supplier payables, freight and duty payables, revolver, term loan, equity), equity roll-forward, FX transaction gains and losses, cash flow lines (tax paid and tax reversals separately), LTM covenant EBITDA, leverage, the covenant in force, headroom, liquidity, shortfall flags; a first row holds the opening position at 2024-02-04 |

### Reference and sealed tables

| Table | Content |
| --- | --- |
| `ref_assumptions` | Planning assumptions (section 15A) |
| `ref_data_dictionary` | Column definitions and lineage tags (section 16) |
| `sealed_world_parameters` | Seeds, draws and price response values (section 15B) |
| `sealed_events_log` | Hidden events (section 14) |

## 18. Schema: extension modules

Eight extension modules are designed now and built when a role needs them; each replaces a simplified core line and must reconcile to it.

| Module | Tables | Replaces in the core | Used in |
| --- | --- | --- | --- |
| Inventory and purchasing | `fact_inventory_week` (location × item), `fact_purchase_order`, `fact_purchase_commitment`, `dim_supplier` | Simplified receipts rule in `fact_inventory_month` | Chapter 3 (deeper inventory analysis) |
| Detailed labour | `fact_labour_week` (store × role) | Store labour line | Chapter 2 |
| Promotions and marketing | `dim_promotion`, `fact_marketing_month` (region × channel) | Flat discount and marketing rates | Chapter 1 |
| Pricing with substitution | Substitution shares within department | No-substitution rule | Chapter 1 |
| Payments | `dim_tender`, `fact_tender_day` | Flat card-fee rate | Work beyond the storyline |
| FX hedging and tariff detail | `fact_fx_hedge`, tariff schedules by product and origin | Unhedged import cost; single duty and tariff rate per item in `fact_cost_history` | Chapters 1, 3 and 6 |
| Full balance sheet | `fact_balance_sheet_month` | `fact_cash_debt_month` | Chapter 6 |

**Seasonal buying** (eighth module): for each seasonal item and season, `fact_seasonal_buy` records the buy quantity (ordered before the window, at landed cost), units sold at full price, units sold at markdown and the markdown price, units written off, and stock-out weeks. The core release already reports counterfactual stock-out weeks (the weeks a window would have run out with emergency receipts switched off); the extension records real stock-outs, which limit sales. It supports buy-quantity decisions of the newsvendor type: underage cost = full price − landed cost; overage cost = landed cost − markdown recovery. Sales during stock-outs show sales, not true demand. It replaces the category-level seasonal markdown and write-down rates in the core and reconciles to them. Used in chapter 3.

**Inventory equation reserved for the extension:** opening + receipts + transfers in − units sold − shrink − write-offs − transfers out = closing, plus open purchase commitments. Columns for transfers, write-offs and commitments are reserved in the design now.

## 19. Generation order

The generator runs traffic first and rolls everything up from it, then builds each plan version behind its firewall, then runs the checks.

1. **Structure:** calendar, holidays, markets, stores and opening timeline, products, cost history, accounts, debt facilities.
2. **World:** load structural parameters; draw seeded parameters and hidden events; seal them.
3. **Traffic:** one row per store per day from opening to the Q3 FY2027 close, closed days included.
    - **Underlying demand:** mature base (705 a day, the underlying FY2026 level of a mature standard store) × format × store strength × ramp-up (linear by calendar days: 0.60 at opening, 0.80 at one year, 0.90 at two, 1.00 at three) × underlying growth × day-of-week shape × monthly seasonality (by calendar month, applied to transactions) × trade-down (1 + response × affordability pressure ÷ 100) × remodel lift × event effects. The qualifying category-wide price effect is 1 throughout the history, because price points did not change.
    - **Closures without recapture:** a remodel closes the store for the 7 days before reopening, and an unplanned disruption closes it for its duration; both carry zero transactions and no recapture.
    - **Holiday mechanics:** holiday closures carry zero; reduced-hours days an authored share; an authored share of a closed day's demand is recaptured on the neighbouring open days; the open day before a closure carries the pre-holiday lift; on any day only the larger of the pre-holiday increment and the recaptured increment is applied.
    - **Month neutrality:** each store-month is rescaled so the holiday mechanics move expected demand between days but never change the month's expected total, because the monthly seasonality already contains holiday shopping and closures.
    - **Noise:** weekly store drift (first-order autoregressive on the log level), then an integer Poisson count around the day's expected value. Drift settings are calibrated by simulation so that a calendar-adjusted noise measure of the final transactions meets the store-total targets from M5.
    - **Published:** date, store, trading status and transactions only.
4. **Item demand:** baseline expected units per item per store-day, then each item's price-response multiplier (section 12).
5. **Items and sales:** expected units per bucket from transactions, units per transaction and within-month shares; integer items per store-day; multinomial allocation across buckets with weekly category drift (compositional, so categories always sum to items); a seasonal sell-through miss lowers its window's full-price units, half of the lost units sell in clearance and the rest are kept as unsold stock for inventory; returns per unit; all amounts in whole cents.
6. **Items:** daily multinomial allocation of each bucket's units across its items by popularity, stored weekly; seasonal items only in their window and clearance period.
7. **Inventory and cost of goods:** landed unit cost from `fact_cost_history` at the real exchange rate; forecasts from observed sales and the public plan; domestic, import and seasonal orders; the daily item ledger with emergency receipts; periodic weighted average cost; shrink in units; end-of-season write-offs; supplier rebates.
8. **Purchases and payables:** purchase records with import deposits at the order month's rate and balances at the shipment month's rate (FX gain = deposit × rate change); store opening receipts by store; payables by payment terms.
9. **Store costs:** labour hours = fixed coverage (2 staff × open hours; 70% of hours on reduced-hours days, none on closure days) + hours per transaction × transactions, costed daily at the provincial minimum wage × 1.21; occupancy accrued daily from opening, closed days included, stepping up at lease renewals by the provincial CPI change over the expiring lease; card fees on net sales plus a fixed amount per square foot for utilities, repairs and supplies, rising with CPI.
10. **Company costs:** distribution (a fixed part rising with CPI + a rate per net unit sold), marketing (each year's budget fixed before the year begins and spent evenly), head office (a fixed annual amount rising with CPI), pre-opening ($40K in the month before opening).
11. **Capital and cash:** capex held in construction in progress until in service, depreciation, interest on the real base rate path, year-to-date tax, payables and deposits, cash flow, revolver, covenant, balance sheet and the equity roll-forward.
12. **Plan versions:** long-range plan, budgets and Q1–Q2 forecasts, each built from its own frozen snapshot (section 10), with its full monthly P&L, cash flow, balance sheet and covenant outlook.
13. **Checks** (section 20): the release gate. The dataset is written to staging folders and checked there; only if every hard check passes do the staged files replace `output/csv` and `data/`. Both folders are replaced as one transaction: if either is locked, every step already taken is undone. A failed run replaces nothing and leaves its report in `output/release_checks_failed.csv`.

## 20. Reconciliation checks

Every hard check must pass exactly (to the cent or unit) or the dataset is rejected. The release gate (`checks.py`) runs them on the staged canonical CSVs, the files that would be published, and on the same build's in-memory detail only where the dataset does not publish it (daily labour, the item ledger, the firewall rebuild). Each result is a row of `release_checks.csv`, published in `data/` with the dataset hash, engine version, GitHub commit and engine source hash: hard (pass or fail), band (inside or outside, never a failure), control total, or metadata.

**Basket and sales:**

- All transaction, unit and returned-unit counts are integers.
- `fact_traffic_day.items` = sum of `fact_sales_category_day.units_sold` for that store and day.
- Items per basket = items ÷ transactions, derived and never rounded.
- Average ticket = net sales ÷ transactions.
- Net units = units sold − units returned.
- Gross sales − discounts − markdowns − returns value = net sales.
- Gross sales = units sold × the item's list price point in `dim_product`, every item-week. The list price, not the realized price: discounts and markdowns legitimately change what the customer paid. The check is valid because no price point changed in the core history (`fact_price_change` is empty); once price changes exist, it must use price-effective dates, and the gate fails until it does.
- Item-week units and net sales sum to category-week totals.
- Stores sum to the company; days → weeks → 4-5-4 months → quarters → years tie exactly.

**Costs and P&L:**

- Labour cost = the sum of daily hours × hourly cost.
- Actual P&L in `fact_pnl_month` = roll-up of the detail tables.
- Gross margin, store contribution, adjusted EBITDA and operating income follow the section 8 definitions.

**Inventory, cash and debt:**

- Inventory: opening + receipts − landed cost of units sold − shrink − write-downs − cost rounding = closing, every category and month; and COGS = landed cost of units sold + shrink + write-downs − supplier rebates. Stock on hand is never negative; landed cost of units sold ties across the category-day, item-week and inventory tables.
- Steady-state emergency receipts from FY2026: below 2% of receipts at cost and below 1% of eligible non-seasonal item-months. FY2025, the warm-up period, is reported separately.
- Turns, holiday build, shrink and gross margin are probabilistic bands from peer filings: each seed, including the real one, is reported against them and never retuned; their failure rates across 100 test seeds are recorded with the parameters. All other checks in this section are hard.
- Cash: opening + flows = closing; cash is at or above $2M unless the revolver is fully drawn (a reported liquidity shortfall, not a failure).
- Debt balances follow draws and repayments; leverage recalculates from its components.
- Assets = liabilities + equity every month, with equity rolled forward from the opening balance sheet (never plugged after it).
- Store labour, occupancy, store contribution, adjusted EBITDA and leverage are reported against their authored levels as probabilistic bands across 100 test seeds; a covenant breach or liquidity shortfall on any seed is reported as a fact of that world.

**Planning and documentation:**

- Firewall test passes for every generated plan version (section 10).
- Every plan version's balance sheet balances, its cash and equity roll forward, and its P&L net income equals its cash-and-debt net income.
- Each version's CPI path, averaged by calendar year, is within 0.5 points of the annual projections in the report it used; the gaps are recorded.
- In the long-range plan, the per-store-day head office and fixed distribution rates times FY2026 base-world trading store-days reproduce the FY2026 base-world amounts to within $1; deflated by CPI, they grow exactly with planned trading store-days; the per-unit distribution cost is unchanged. Budgets keep the company totals.
- No plan version references data after its as-of date.
- Every column appears in `ref_data_dictionary` with a lineage tag.
- Every assumption used by a version exists in `ref_assumptions` under its assumption set.

**Published data:**

- The canonical manifest lists every canonical CSV with its SHA-256 hash and row count; a stale hash, a missing entry or a missing file fails the gate, and a full regeneration from the seed must match it byte for byte.
- Every published column has exactly one dictionary entry; a missing entry, a column out of order or a value that does not fit its declared type, scale or nullability stops the writer.
- Each published Parquet file is a derivative of its canonical CSV, not a second source of truth: read back through the canonical writer, it reproduces the CSV byte for byte, and it carries its own hash in the public manifest.
- `release_checks.csv` is a release report, not part of the canonical dataset: the dataset hash it records is the hash of the canonical manifest, which cannot include the report itself. The report's own hash and row count are recorded in `report_manifest.csv` beside the canonical CSVs and in the public manifest.
- After loading into PostgreSQL, row counts equal the canonical manifest, the report's row count equals `report_manifest.csv`, and control totals (transactions, items, net sales, net units, cost of goods, closing cash) equal the release report.
- The release build requires the GitHub commit of the engine code; the commit, engine version, engine source hash and dataset hash are recorded, and a missing or inconsistent value rejects the dataset. No public file holds a sealed parameter ID or sealed value: the gate scans the staged CSVs and Parquet files (read as values, not as compressed bytes), the report, both manifests, the notebooks, the seal commitment, the structure files with the dictionary, and the validation records, the same files the leak test scans.

## 21. Stage 1 calibration plan

M5 records unit sales, not transactions, so it informs only descriptive sales activity, seasonality (including holiday-period seasonality), store variation, volatility and item concentration. It did not measure Canadian holidays. Transactions and average ticket are calibrated from public retailer ranges and authored relationships; official statistics supply macro history; everything causal, such as price response, is authored.

| Behaviour | Source | Used for |
| --- | --- | --- |
| Day-of-week sales pattern | M5 | Unit-sales shape by day of week; applied to transactions through an authored neutral bridge (weekend basket multiplier 1.00 in the base world, tested in scenarios) |
| Seasonality shape by category | M5 | Category seasonality |
| Sales variation between stores | M5 | Store level factor range |
| Week-to-week volatility and persistence | M5 | Category noise and persistence (store-category units) |
| Store-total weekly noise and persistence | M5 (unit proxy) | Store traffic drift; validated on calendar-adjusted Kettlerock transactions |
| Item-level intermittent demand and concentration | M5 | Item baseline shares |
| Holiday-period sales patterns | M5 (descriptive only) | Descriptive holiday-seasonality evidence, mapped to Kettlerock's Canadian calendar through an authored relationship; holiday lift sizes are authored |
| Comparable sales and transaction/ticket ranges | Public filings of discount retailers | Transaction and ticket levels and growth ranges; the transactions versus ticket split of sales growth is an authored relationship |
| Gross margin and SG&A ranges | Public filings | Cost structure checks |
| Store opening pace and ramp-up | Public filings | Ramp-up sanity check |
| CAD/USD, base rate, CPI, minimum wages | Bank of Canada, Statistics Canada, provincial governments | Observed history (tag O) |
| Price response | Authored range, not M5 | Ranges in `ref_assumptions`; drawn values sealed; tested in scenarios |
| Inventory cover and shrink unit rate | Public filings (turns, shrink) | Solved once on the FY2026 base world, then frozen; validated on 100 test seeds (`02_engine/validation/`) |

**Output of Stage 1:** `01_calibration/calibrated_parameters.csv`, one row per generator driver. Every business assumption, behavioural parameter, cost rate, range and authored relationship the generator uses appears once in this table, and none exists only as a number in code; structural constants such as days in a week or months in a year stay in code. The table feeds `ref_assumptions` (the ranges visible in the story) and `sealed_world_parameters` (the exact values drawn). Sealed values never appear in this public file: a row points to its sealed draw by `sealed_parameter_id` only. M5 is credited per its usage terms, and its raw data is never committed to the repository.

| Column | Content |
| --- | --- |
| parameter\_id, parameter\_name | Identifier and short name |
| parameter\_group | Store economics, demand shape, variation, growth, pricing, working capital, calendar, macro, capital |
| grain | Time grain (daily, weekly, monthly, annual), basis (units, transactions, sales dollars, cost), level (store, category, province, company) and, for a percentage, its denominator |
| unit | Unit of the value |
| central\_value, lower\_bound, upper\_bound | The calibrated or authored central value and its range |
| distribution | How the value is drawn, for parameters drawn per seed |
| source\_ids | One or more `source_id` values from the benchmark source register, or "authored" |
| evidence\_tag | Lineage tag from section 16 (B, O, A, S, E, D, R) |
| method | Taken directly, midpoint of a range, derived, or authored and checked against a range |
| rationale | Why this value, and where it sits relative to the evidence |
| evidence\_confidence | High, medium or low: how solid the evidence is |
| modeling\_confidence | High, medium or low: how sure the Kettlerock value is right |
| constraint | Parameters this one is tied to, and which of them is derived (for example sales = transactions × average ticket) |
| downstream\_table | Table or generation step that reads it |
| validation\_target | What the generated data is checked against |
| sealed\_parameter\_id | Pointer to the sealed draw, where one exists |

**Benchmark source register:** every external figure or series used for calibration (filings, M5 summary statistics, government series) is logged in `01_calibration/benchmark_sources.csv`, one row per extracted value, so "calibrated to public benchmarks" can be checked line by line.

| Column | Content |
| --- | --- |
| source\_id | Unique key, referenced by the data dictionary, `ref_assumptions` and the parameter table |
| source\_type | Filing, dataset, government series or legislation |
| company\_or\_publisher | Company, dataset owner or statistical agency |
| document | Document or dataset name, form type and filing or release date |
| source\_location | Page, table, section, or dataset column the value came from |
| metric | What was extracted, in the source's own definition |
| period | Fiscal period with calendar months, or date range |
| extracted\_value | The value as reported |
| unit | Unit of the extracted value (%, $, count, rate) |
| use\_in\_kettlerock | Parameter or range it informs, and how |
| url | Link to the source |
| retrieval\_date | Date the value was extracted |

## 22. Storyline: the FY2028 planning season

The project follows one planning season at Kettlerock, from the Q3 FY2027 close in November 2026 to the late-January 2027 board meeting that approves the FY2028 plan and the refreshed long-range plan. Seven chapters answer the season's questions in dependency order; each chapter's decision becomes the starting point for the next, so the FY2028 plan is built in layers.

The setting: supplier costs are rising against fixed price points, the newest Atlantic stores are still ramping, and each autumn the holiday inventory build pushes leverage up just as the October quarter-end test arrives, and the covenant steps down to 4.00x at the Q4 FY2027 test and to 3.50x at the Q4 FY2028 test, so the FY2028 plan must deleverage within the year. The private equity owner wants a credible exit plan at the same board meeting.

| Chapter | Question | Led by | Builds on | Data |
| --- | --- | --- | --- | --- |
| 0. Where we stand | How is FY2027 tracking against budget, why, and what must Q4 deliver? | FP&A | Baseline | Core |
| 1. The $1.25 problem | How should Kettlerock protect margin when costs rise but price points are fixed? | Strategic finance with merchandising | Margin variance from chapter 0 | Core; tariff detail optional |
| 2. Fix, move or close | Which stores should be renewed, fixed, relocated or closed, especially where leases expire in FY2028–FY2029? | Strategic finance with real estate | Store profitability under the chapter 1 margin structure | Core + authored sales-transfer assumption |
| 3. Cash before Christmas | How can peak borrowing fall without losing holiday sales? | Supply chain finance with treasury | Store base after chapter 2 | Core + seasonal buying extension |
| 4. Grow or protect | How many openings a year can the business afford under the covenant? | Strategic finance | New-store profile (chapter 2) and cash profile (chapter 3) | Core |
| 5. Go west? | Should affordable growth go to Western Canada or to more stores in the East? | Strategic finance with real estate and supply chain | Affordable pace (chapter 4) | Core + western cost and distribution-centre inputs, specified with the chapter |
| 6. Ready to sell | Which initiatives create the most exit value, and how do the owner's returns respond to exit timing and multiple? | Strategic finance for the owner | Every earlier chapter's initiative | Core + long-range plan |

- **Chapter 0, Where we stand.** Year-to-date variance against the FY2027 budget, split into transactions and ticket, comparable and new stores, category mix and margin drivers; accuracy of the May and August forecasts; the Q3 reforecast, what the holiday quarter must deliver, and the full-year covenant outlook. Output: the starting point of the FY2028 plan and the measured list of problems the year has exposed.
- **Chapter 1, The $1.25 problem.** The margin gap broken into product cost, mix, markdowns and shrink; where price points have room by category, item and store type; the transaction risk of broad price moves; absorbing costs, selective price-point moves, pack-size changes and domestic sourcing compared on break-even volume loss, tested across the full range of customer price response. Output: the FY2028 pricing and sourcing plan and a new margin structure by category and store.
- **Chapter 2, Fix, move or close.** Every store ranked on four-wall profitability under the new margins; weak results traced to market, execution or cost; Atlantic stores separated into underperforming versus still ramping; each expiring lease assessed for renewal, rent renegotiation, remodel, relocation or closure, with remodel returns and closure savings net of sales moving to sister stores. Output: the FY2028 store base and the profile of a good Kettlerock store.
- **Chapter 3, Cash before Christmas.** Monthly cash tied up in inventory; seasonal sell-through at full price, at markdown and not at all; newsvendor-based buy depths; the value of better import terms; inventory targets; the resulting peak borrowing and covenant headroom. Output: the FY2028 cash plan and the funding room for growth.
- **Chapter 4, Grow or protect.** Cohort payback against the 3-year hurdle; accelerated, planned and slowed opening paces run month by month through cash and the covenant, including the pre-holiday peak; EBITDA effects of ramping stores and pre-opening costs. Output: the affordable opening pace.
- **Chapter 5, Go west?** Western store economics at western rents and wages; the store count at which a second distribution centre beats freight or a third-party warehouse; filling the East, full western entry and a western test cluster valued against each other. Output: the regional growth plan and its capital.
- **Chapter 6, Ready to sell.** EBITDA normalized as a buyer would, including pre-opening, one-offs, currency effects and the 53-week FY2029; the value bridge across EBITDA growth, multiple and debt paydown; initiatives ranked by value for capital and risk; owner returns by exit year and multiple. Output: the value creation plan.

**First release:** chapters 0 and 1. Later chapters follow in order, each in its own folder (section 23).

- When the season's work is complete, the sealed events log is opened and compared with the diagnosis.
- Multi-seed robustness: the unchanged methods are applied to 3–4 other seeds, reporting where they hold and where they fail.

## 23. Repository structure

One repository holds the company, the engine and a folder per chapter of the planning season; each chapter is written in the voice of the role that leads it.

```
kettlerock-value-stores/
├── README.md                          (framing, disclosure, storyline)
├── 00_company/                        (this specification)
├── 01_calibration/                    (Stage 1: how retail behaves)
│   ├── benchmark_sources.csv          (one row per external figure or series; columns in section 21)
│   ├── calibrated_parameters.csv      (one row per generator driver; columns in section 21)
│   ├── calibrated_parameter_vectors.csv (multi-value parameters)
│   └── m5_patterns.ipynb, outputs/, sources/
├── 02_engine/                         (Stage 2: the generator)
│   ├── pyproject.toml
│   ├── src/kettlerock_engine/         (calendar, world, traffic, baskets, inventory, finance, plans, checks)
│   ├── tests/                         (pytest)
│   ├── notebooks/engine_walkthrough.ipynb
│   ├── schemas/                       (PostgreSQL schema and COPY loader)
│   ├── tools/                         (master-file builders; inventory calibration and validation)
│   ├── validation/                    (base-world calibration and 100-seed validation records)
│   ├── commitment/                    (seal commitment manifest and commitments ledger; public)
│   ├── config/                        (points to 01_calibration; never copies it)
│   └── data/                          (published Parquet files and manifest)
├── 03_ch0_where_we_stand/             (FP&A)
├── 04_ch1_price_points/               (strategic finance with merchandising)
├── 05_ch2_store_portfolio/            (strategic finance with real estate)
├── 06_ch3_working_capital/            (supply chain finance with treasury)
├── 07_ch4_expansion_pace/             (strategic finance)
├── 08_ch5_regional_growth/            (strategic finance with real estate and supply chain)
└── 09_ch6_value_creation/             (strategic finance for the owner)
```

**Data outputs.** The engine writes canonical CSV files and a manifest (file, SHA-256 hash, row count). Every column is serialized from its data dictionary entry, never from library defaults: columns in dictionary order, rows in key order, decimals at exactly their declared scale (formatted by integer arithmetic, and refused if a value would need rounding), integers without a decimal point, dates as YYYY-MM-DD, an empty field for null, UTF-8 with `\n` line endings, all through one writer. PostgreSQL is loaded from those exact files with `COPY` and checked against them; it is a loaded copy, not a separate source. The visible tables are published in `02_engine/data/` as Parquet derivatives (amounts as fixed-point decimals at their dictionary scale, never floating point; pyarrow pinned, because Parquet bytes depend on its version), with `release_checks.csv`, a public manifest giving each table's canonical CSV hash and Parquet hash, and `README.md`. A release takes two commits: the engine code first, then a build with that commit's SHA (`--commit`), then the data. `python -m kettlerock_engine.checks` verifies a release against its manifest and the current engine source. The canonical CSVs and the `sealed/` folder (the seed and the sealed world file, which holds the sealed parameter draws and the events log) are kept out of the repository; the sealed files are released after the season (section 15).

**Stable identifiers.** Store, product, category and fiscal-period identifiers are fixed in the structure step and never change between regenerations or depend on random draws. Event identifiers are stable for a given seed and live in the sealed log.

Sealed outputs are stored outside the analysis folders until each analysis is finished.
