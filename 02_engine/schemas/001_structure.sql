-- Milestone 1: structure tables. Loaded from the canonical CSVs in output/csv with COPY (see load_structure.sql).
CREATE SCHEMA IF NOT EXISTS kettlerock;
SET search_path TO kettlerock;

DROP TABLE IF EXISTS dim_date CASCADE;
CREATE TABLE dim_date (
    date_id INTEGER NOT NULL,
    date DATE NOT NULL,
    day_of_week TEXT NOT NULL,
    day_of_week_num INTEGER NOT NULL,
    fiscal_year INTEGER NOT NULL,
    fiscal_quarter INTEGER NOT NULL,
    fiscal_month INTEGER NOT NULL,
    fiscal_month_name TEXT NOT NULL,
    fiscal_week INTEGER NOT NULL,
    fiscal_day_of_year INTEGER NOT NULL,
    is_53_week_year INTEGER NOT NULL,
    calendar_year INTEGER NOT NULL,
    calendar_month INTEGER NOT NULL,
    PRIMARY KEY (date_id)
);

DROP TABLE IF EXISTS dim_holiday CASCADE;
CREATE TABLE dim_holiday (
    holiday_id TEXT NOT NULL,
    date DATE NOT NULL,
    calendar_year INTEGER NOT NULL,
    province TEXT NOT NULL,
    holiday_key TEXT NOT NULL,
    holiday_name TEXT NOT NULL,
    trading_status TEXT NOT NULL,
    legal_basis TEXT NOT NULL,
    source_id TEXT NOT NULL,
    PRIMARY KEY (holiday_id)
);

DROP TABLE IF EXISTS dim_market CASCADE;
CREATE TABLE dim_market (
    market_id TEXT NOT NULL,
    region TEXT NOT NULL,
    province TEXT NOT NULL,
    city TEXT NOT NULL,
    stores_open INTEGER NOT NULL,
    stores_including_planned INTEGER NOT NULL,
    PRIMARY KEY (market_id)
);

DROP TABLE IF EXISTS dim_store CASCADE;
CREATE TABLE dim_store (
    store_id TEXT NOT NULL,
    store_name TEXT NOT NULL,
    market_id TEXT NOT NULL,
    region TEXT NOT NULL,
    province TEXT NOT NULL,
    city TEXT NOT NULL,
    location_type TEXT NOT NULL,
    format TEXT NOT NULL,
    selling_sq_ft INTEGER NOT NULL,
    open_date DATE NOT NULL,
    status TEXT NOT NULL,
    cohort_year INTEGER NOT NULL,
    lease_term_start DATE NOT NULL,
    lease_term_end DATE NOT NULL,
    lease_renewals_taken INTEGER NOT NULL,
    remodel_reopen_date DATE,
    occupancy_cost_per_sq_ft NUMERIC(10,2) NOT NULL,
    annual_occupancy_cost NUMERIC(14,2) NOT NULL,
    PRIMARY KEY (store_id)
);

DROP TABLE IF EXISTS dim_product CASCADE;
CREATE TABLE dim_product (
    product_id TEXT NOT NULL,
    product_name TEXT NOT NULL,
    category_id TEXT NOT NULL,
    category TEXT NOT NULL,
    department_id TEXT NOT NULL,
    department TEXT NOT NULL,
    price_point NUMERIC(6,2) NOT NULL,
    import_flag SMALLINT NOT NULL,
    supplier_currency TEXT NOT NULL,
    base_supplier_cost NUMERIC(12,4) NOT NULL,
    inbound_freight_rate NUMERIC(8,4) NOT NULL,
    duty_tariff_rate NUMERIC(8,4) NOT NULL,
    base_landed_cost_cad NUMERIC(12,4) NOT NULL,
    product_margin_at_ticket NUMERIC(8,4) NOT NULL,
    seasonal_window TEXT,
    launch_date DATE NOT NULL,
    discontinue_date DATE,
    PRIMARY KEY (product_id)
);

DROP TABLE IF EXISTS fact_cost_history CASCADE;
CREATE TABLE fact_cost_history (
    product_id TEXT NOT NULL,
    effective_date DATE NOT NULL,
    supplier_cost NUMERIC(12,4) NOT NULL,
    supplier_currency TEXT NOT NULL,
    inbound_freight_rate NUMERIC(8,4) NOT NULL,
    duty_tariff_rate NUMERIC(8,4) NOT NULL,
    change_reason TEXT NOT NULL,
    PRIMARY KEY (product_id, effective_date)
);

DROP TABLE IF EXISTS dim_account CASCADE;
CREATE TABLE dim_account (
    account_id TEXT NOT NULL,
    account_name TEXT NOT NULL,
    account_group TEXT NOT NULL,
    sign SMALLINT NOT NULL,
    PRIMARY KEY (account_id)
);

DROP TABLE IF EXISTS dim_scenario CASCADE;
CREATE TABLE dim_scenario (
    scenario_id TEXT NOT NULL,
    scenario_type TEXT NOT NULL,
    scenario_case TEXT,
    planning_cycle TEXT,
    as_of_date DATE,
    actuals_through DATE NOT NULL,
    version_status TEXT,
    assumption_set_id TEXT,
    prepared_by TEXT NOT NULL,
    PRIMARY KEY (scenario_id)
);

DROP TABLE IF EXISTS dim_debt_facility CASCADE;
CREATE TABLE dim_debt_facility (
    facility_id TEXT NOT NULL,
    facility_name TEXT NOT NULL,
    original_amount NUMERIC(16,2),
    facility_limit NUMERIC(16,2),
    annual_amortization_pct NUMERIC(8,4),
    spread_over_base_pp NUMERIC(8,4) NOT NULL,
    covenant_max_leverage NUMERIC(8,4) NOT NULL,
    internal_headroom NUMERIC(8,4) NOT NULL,
    PRIMARY KEY (facility_id)
);
