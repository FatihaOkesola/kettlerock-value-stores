# Kettlerock engine

The engine builds Kettlerock's synthetic data from the calibrated parameters in `01_calibration`. It is a small Python package: `src/kettlerock_engine` holds the code, `tests/` verifies it with pytest, and `notebooks/engine_walkthrough.ipynb` runs it step by step with explanations.

| Folder | Contents |
| --- | --- |
| `src/kettlerock_engine/` | Engine modules, one per stage of the generation order |
| `config/engine.toml` | Paths to the calibration files (read in place, never copied) |
| `config/structure/` | Authored structure: store list, product catalogue, closure rules, planning versions, the long-range plan's opening schedule |
| `tools/` | Scripts that produced the structure files (re-running them reproduces the files byte for byte), and `validate_inventory.py`, `validate_finance.py` and `validate_plans.py`, which write the calibration and validation records |
| `validation/` | `inventory_base_world.csv` and `finance_base_world.csv` (the base-world calibrations), `inventory_seed_validation.csv` and `finance_seed_validation.csv` (one row per public test seed at the frozen values), `plans_cpi_check.csv` (each plan version's CPI path against the Bank of Canada's annual projections) and `plans_lrp_fixed_cost_check.csv` (the long-range plan's fixed costs per trading store-day) |
| `schemas/` | PostgreSQL table definitions and the `COPY` loader |
| `tests/` | Automated checks against the specification and the calibrated parameters |
| `commitment/` | The published seal: `commitment_manifest.csv` and the `commitments.csv` ledger |

## Running it

From the `02_engine` folder, with Python 3.11 or later:

```
pip install -e .[dev]
python -m kettlerock_engine.build
python -m pytest
```

The build writes canonical CSV files and `manifest.csv` (each file's SHA-256 hash and row count) to `output/csv`. It always builds the structure tables; the trading history (`fact_traffic_day`, `fact_sales_category_day`, `fact_sales_item_week`, `fact_inventory_month`, the full `fact_cost_history`, `fact_store_cost_month`, `fact_company_cost_month`, `fact_capex_month`, `fact_pnl_month` and `fact_cash_debt_month`, the plan versions' rows in the last three, `fact_driver_plan`, `fact_macro_month` and `ref_assumptions`) is built only when the seal described below verifies. These files are the single source of truth. PostgreSQL tables are created with `schemas/001_structure.sql`, `schemas/002_history.sql`, `schemas/003_inventory.sql`, `schemas/004_finance.sql` and `schemas/005_plans.sql` and loaded with `schemas/load_structure.sql` and `schemas/load_history.sql`; the loaded row counts are checked against the manifest, and the history loader checks that landed cost of units sold ties across tables that the inventory roll-forward holds, that the actual P&L ties to its detail tables, and, for the actuals and every plan version, that net income agrees between the P&L and the cash and debt table, that the balance sheet balances and that cash, equity, net debt and leverage roll forward and recalculate.

## Inventory calibration and validation

The cover target and the shrink unit rate are solved once on the FY2026 base world (the public plan, with no events and no noise) and frozen in `calibrated_parameters.csv`. They are then validated on 100 independent public test seeds, never the private one:

```
python tools/validate_inventory.py
```

Hard checks (the inventory roll-forward, stock never negative, the landed-cost ties, steady-state emergency receipts from FY2026) must pass on every seed. Turns, holiday build, shrink and gross margin are probabilistic bands from peer filings; the number of test seeds outside each band is documented in its parameter row, and a seed outside a band is reported, never retuned.

## Costs, capital and cash: calibration and validation

The fixed distribution and head-office costs, the distribution rate per net unit sold and the fixed other store costs per square foot are set once from the FY2026 base world, and the marketing budgets from the public plan; all are frozen in `calibrated_parameters.csv`. `tools/validate_finance.py` recomputes each value, fails if any differs from the parameter file, and runs the same 100 public test seeds:

```
python tools/validate_finance.py
```

Labour, the P&L roll-up, the cash flow (direct method equal to indirect), the cash floor, debt, leverage, the balance-sheet identity and the equity roll-forward are hard checks on every seed. Store labour, occupancy, store contribution, adjusted EBITDA and leverage are reported against their authored levels; covenant breaches, full revolver draws and liquidity shortfalls are recorded by seed and quarter as facts of each world, never as build failures.

## Plan versions

The engine builds five plan versions: the FY2026 and FY2027 budgets, the long-range plan to FY2030, and the Q1 and Q2 FY2027 forecasts. Each is built from one frozen snapshot holding only what was known on its as-of date: actuals to its actuals-through date, supplier costs in effect, committed openings and remodels, leases as they then stood, and macro data already published, with the latest Bank of Canada Monetary Policy Report for the CPI outlook. The firewall test changes everything after those cut-offs, rebuilds each version and requires an identical result. Every assumption a version used is listed in `ref_assumptions`, and every macro month in `fact_macro_month` is tagged observed, outlook or authored with its source.

The budgets, the long-range plan and the forecasts are generated planning cases, not management-approved or covenant-cleared plans: none includes a covenant remedy, and a version whose own numbers project a breach keeps it. In the long-range plan, head office and the fixed part of distribution are planned per trading store-day, so they step up as the estate grows; in forecasts, markdowns and inventory write-downs take last year's same-month rate without year-to-date scaling, a seasonal comparability rule.

```
python tools/validate_plans.py
```

writes each version's CPI path, averaged by calendar year, against the report's annual projections, and the long-range plan's fixed-cost check: the per-store-day rates reproducing the FY2026 base-world amounts, and planned trading store-days by year.

## The sealed world

Some drivers of the history are hidden from the analyst until the planning season ends. Their ranges and rules are public in `calibrated_parameters.csv`; the values actually used are drawn once from a private 256-bit seed and frozen in `sealed/sealed_world.csv`.

```
python -m kettlerock_engine.seal --commit <40-character GitHub commit SHA>
python -m kettlerock_engine.seal --verify
```

Sealing runs after the final GitHub commit of the calibration, specification and engine, and records that commit. `commitment/commitment_manifest.csv` publishes separate SHA-256 hashes of the exact bytes of the seed and the sealed file, with the commit, the engine version and the hashes of the calibration files and specification. The sealed file is canonical: UTF-8, rows sorted by key, numbers at ten decimal places, `\n` line endings and no timestamps.

History is built only when the private files match the published hashes and the seed reproduces the sealed file exactly under the current inputs. Later edits to the specification or calibration files are reported but allowed, because the redraw check fails if any of them would change a sealed value. A seal is never overwritten: a correction adds a new commitment to `commitments.csv` with the reason the earlier one was replaced. No public output contains a sealed parameter ID or value (`tests/test_leak.py`). After the season, the seed and sealed file are released so anyone can recompute the hashes and regenerate the world.
