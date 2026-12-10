-- Plan versions (Milestone 7). Loaded from the canonical CSVs in output/csv with COPY (see load_history.sql).
-- Run after 004_finance.sql. Plan rows of the P&L, capex and cash/debt tables live in the Milestone 6 tables,
-- keyed by scenario_id; the tables below are new.
CREATE SCHEMA IF NOT EXISTS kettlerock;
SET search_path TO kettlerock;

-- One row per version, fiscal month, entity (a store, a category, or COMPANY) and driver:
-- transactions, average_ticket, labour_hours (stores); transactions, average_ticket, stores_trading, openings,
-- comparable_transactions_growth, comparable_ticket_growth (COMPANY); net_sales_share, cost_of_goods_rate (categories).
DROP TABLE IF EXISTS fact_driver_plan CASCADE;
CREATE TABLE fact_driver_plan (
    scenario_id TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    fiscal_month INTEGER NOT NULL,
    entity_id TEXT NOT NULL,
    driver TEXT NOT NULL,
    value NUMERIC(20,6) NOT NULL,
    unit TEXT NOT NULL,
    PRIMARY KEY (scenario_id, fiscal_year, fiscal_month, entity_id, driver)
);

-- One row per version, calendar month, series and geography. value_type: observed (published data), outlook
-- (a published forward value: a Bank of Canada projection or an announced minimum wage), authored (a Kettlerock
-- assumption). For the ACT rows, the final historical dataset, as_of_date is the date each series was retrieved
-- (benchmark_sources.csv); for a plan version it is the version's as-of date.
DROP TABLE IF EXISTS fact_macro_month CASCADE;
CREATE TABLE fact_macro_month (
    scenario_id TEXT NOT NULL,
    as_of_date DATE NOT NULL,
    period TEXT NOT NULL,
    series TEXT NOT NULL,
    geography TEXT NOT NULL,
    value NUMERIC(14,4) NOT NULL,
    unit TEXT NOT NULL,
    value_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    PRIMARY KEY (scenario_id, period, series, geography)
);

-- Planning assumptions (spec section 15A): every assumption a generated version used, under its assumption set.
DROP TABLE IF EXISTS ref_assumptions CASCADE;
CREATE TABLE ref_assumptions (
    assumption_id TEXT NOT NULL,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    unit TEXT NOT NULL,
    scope TEXT NOT NULL,
    effective_from DATE NOT NULL,
    effective_to DATE NOT NULL,
    assumption_set_id TEXT NOT NULL,
    origin TEXT NOT NULL,
    source TEXT NOT NULL,
    rationale TEXT NOT NULL,
    confidence TEXT NOT NULL,
    used_by TEXT NOT NULL,
    PRIMARY KEY (assumption_set_id, assumption_id, scope, effective_from)
);
