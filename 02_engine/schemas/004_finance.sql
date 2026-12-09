-- Costs, capital and cash (Milestone 6). Loaded from the canonical CSVs in output/csv with COPY (see load_history.sql).
-- Run after 003_inventory.sql. Amounts in dollars to $0.0001.
CREATE SCHEMA IF NOT EXISTS kettlerock;
SET search_path TO kettlerock;

-- One row per store, fiscal month and store-cost account (6000 store labour, 6100 occupancy, 6200 other store costs).
-- labour_hours and wage_rate are filled on the labour row only; wage_rate = labour cost / labour hours for the month.
DROP TABLE IF EXISTS fact_store_cost_month CASCADE;
CREATE TABLE fact_store_cost_month (
    scenario_id TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    fiscal_month INTEGER NOT NULL,
    store_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    labour_hours NUMERIC(14,4),
    wage_rate NUMERIC(10,4),
    amount NUMERIC(18,4) NOT NULL,
    PRIMARY KEY (scenario_id, fiscal_year, fiscal_month, store_id, account_id)
);

-- One row per cost centre, fiscal month, account and component: distribution (DC: fixed, per net unit),
-- marketing (budget), head office (fixed) and pre-opening costs (the opening store is the cost centre).
DROP TABLE IF EXISTS fact_company_cost_month CASCADE;
CREATE TABLE fact_company_cost_month (
    scenario_id TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    fiscal_month INTEGER NOT NULL,
    cost_centre_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    component TEXT NOT NULL,
    amount NUMERIC(18,4) NOT NULL,
    PRIMARY KEY (scenario_id, fiscal_year, fiscal_month, cost_centre_id, account_id, component)
);

-- One row per capital project and fiscal month of spend: new store, remodel, maintenance (one project per store).
-- in_service_date is the opening or reopening date; maintenance is in service when spent.
DROP TABLE IF EXISTS fact_capex_month CASCADE;
CREATE TABLE fact_capex_month (
    scenario_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    project_type TEXT NOT NULL,
    store_id TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    fiscal_month INTEGER NOT NULL,
    spend NUMERIC(18,4) NOT NULL,
    in_service_date DATE,
    PRIMARY KEY (scenario_id, project_id, fiscal_year, fiscal_month)
);

-- One row per entity (a store, or COMPANY for company-level lines), fiscal month and account (dim_account).
-- Amounts are positive in their natural direction; dim_account.sign gives each account's effect on profit.
DROP TABLE IF EXISTS fact_pnl_month CASCADE;
CREATE TABLE fact_pnl_month (
    scenario_id TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    fiscal_month INTEGER NOT NULL,
    entity_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    amount NUMERIC(18,4) NOT NULL,
    PRIMARY KEY (scenario_id, fiscal_year, fiscal_month, entity_id, account_id)
);

-- One row per fiscal month, plus the opening position at 2024-02-04 (fiscal_year 2024, fiscal_month 12,
-- row_type 'opening position': the close of the month before the history; flow columns are empty).
-- Balance sheet: total_assets = total_liabilities + equity in every row.
-- Equity roll-forward: equity = previous equity + net_income - distributions - cost_rounding.
-- Cash: previous cash + net_cash_flow = cash; net_cash_flow = operating_cash_flow - capex_paid - term_loan_repaid
--       + revolver_drawn - revolver_repaid - distributions_paid.
-- Covenant: leverage = net_debt / ltm_covenant_ebitda, empty when LTM covenant EBITDA is not positive; covenant_max is
--           the covenant in force (6.00 from Q4 FY2025, 4.75 from Q4 FY2026, 4.00 from Q4 FY2027, 3.50 from Q4 FY2028).
-- The opening position's equity is modelled opening book equity (no acquisition goodwill), not an observed figure.
DROP TABLE IF EXISTS fact_cash_debt_month CASCADE;
CREATE TABLE fact_cash_debt_month (
    scenario_id TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    fiscal_month INTEGER NOT NULL,
    row_type TEXT NOT NULL,
    cash NUMERIC(18,4) NOT NULL,
    inventory NUMERIC(18,4) NOT NULL,
    supplier_deposits NUMERIC(18,4) NOT NULL,
    construction_in_progress NUMERIC(18,4) NOT NULL,
    fixed_assets_cost_store NUMERIC(18,4) NOT NULL,
    fixed_assets_cost_it NUMERIC(18,4) NOT NULL,
    accumulated_depreciation_store NUMERIC(18,4) NOT NULL,
    accumulated_depreciation_it NUMERIC(18,4) NOT NULL,
    net_fixed_assets NUMERIC(18,4) NOT NULL,
    total_assets NUMERIC(18,4) NOT NULL,
    supplier_payables NUMERIC(18,4) NOT NULL,
    freight_duty_payables NUMERIC(18,4) NOT NULL,
    revolver NUMERIC(18,4) NOT NULL,
    term_loan NUMERIC(18,4) NOT NULL,
    total_liabilities NUMERIC(18,4) NOT NULL,
    equity NUMERIC(18,4) NOT NULL,
    net_income NUMERIC(18,4),
    distributions NUMERIC(18,4),
    cost_rounding NUMERIC(18,4),
    fx_transaction_gain NUMERIC(18,4),
    depreciation NUMERIC(18,4),
    receipts_from_sales NUMERIC(18,4),
    supplier_rebates_received NUMERIC(18,4),
    supplier_payments NUMERIC(18,4),
    import_deposits_paid NUMERIC(18,4),
    import_balances_paid NUMERIC(18,4),
    freight_duty_paid NUMERIC(18,4),
    store_labour_paid NUMERIC(18,4),
    occupancy_paid NUMERIC(18,4),
    other_store_costs_paid NUMERIC(18,4),
    distribution_paid NUMERIC(18,4),
    marketing_paid NUMERIC(18,4),
    head_office_paid NUMERIC(18,4),
    pre_opening_paid NUMERIC(18,4),
    interest_paid NUMERIC(18,4),
    tax_paid NUMERIC(18,4),
    tax_reversal_received NUMERIC(18,4),
    operating_cash_flow NUMERIC(18,4),
    capex_paid NUMERIC(18,4),
    term_loan_repaid NUMERIC(18,4),
    revolver_drawn NUMERIC(18,4),
    revolver_repaid NUMERIC(18,4),
    distributions_paid NUMERIC(18,4),
    net_cash_flow NUMERIC(18,4),
    ltm_covenant_ebitda NUMERIC(18,4),
    net_debt NUMERIC(18,4),
    leverage NUMERIC(10,4),
    covenant_test_month INTEGER,
    covenant_status TEXT,
    covenant_max NUMERIC(6,2),
    headroom NUMERIC(10,4),
    internal_policy_met INTEGER,
    liquidity NUMERIC(18,4),
    liquidity_shortfall INTEGER,
    cash_floor_shortfall INTEGER,
    PRIMARY KEY (scenario_id, fiscal_year, fiscal_month)
);
