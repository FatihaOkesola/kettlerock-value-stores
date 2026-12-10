-- Release tables (Milestone 8). Loaded from the canonical CSVs in output/csv with COPY (see load_history.sql).
-- Run after 005_plans.sql.
CREATE SCHEMA IF NOT EXISTS kettlerock;
SET search_path TO kettlerock;

-- One row per version and capital project. Project IDs repeat across versions (a store's maintenance project
-- appears in the actuals and in every plan), so the key is (scenario_id, project_id).
-- standard_cost is the authored cost of a new store or remodel; maintenance is a run-rate and has none.
-- total_spend and the spend months cover only the months this version publishes in fact_capex_month.
DROP TABLE IF EXISTS dim_capex_project CASCADE;
CREATE TABLE dim_capex_project (
    scenario_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    project_type TEXT NOT NULL,
    store_id TEXT NOT NULL,
    standard_cost NUMERIC(16,4),
    total_spend NUMERIC(18,4) NOT NULL,
    first_spend_fiscal_year INTEGER NOT NULL,
    first_spend_fiscal_month INTEGER NOT NULL,
    last_spend_fiscal_year INTEGER NOT NULL,
    last_spend_fiscal_month INTEGER NOT NULL,
    in_service_date DATE,
    PRIMARY KEY (scenario_id, project_id)
);

-- One row per item price-point change. No price point changed in the core history, so the table is empty;
-- price analysis proposals use the same shape.
DROP TABLE IF EXISTS fact_price_change CASCADE;
CREATE TABLE fact_price_change (
    product_id TEXT NOT NULL,
    effective_date DATE NOT NULL,
    old_price_point NUMERIC(6,2) NOT NULL,
    new_price_point NUMERIC(6,2) NOT NULL,
    scope TEXT NOT NULL,
    store_ids TEXT,
    PRIMARY KEY (product_id, effective_date)
);

-- One row per published column: its type, scale, nullability, unit, grain, definition and origin tag.
DROP TABLE IF EXISTS ref_data_dictionary CASCADE;
CREATE TABLE ref_data_dictionary (
    table_name TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    column_name TEXT NOT NULL,
    data_type TEXT NOT NULL,
    scale INTEGER,
    nullable INTEGER NOT NULL,
    unit TEXT NOT NULL,
    grain TEXT NOT NULL,
    definition TEXT NOT NULL,
    origin_tag TEXT NOT NULL,
    source_id TEXT,
    PRIMARY KEY (table_name, column_name)
);

-- One row per release check, written by the release gate (checks.py). value and tolerance are text because a
-- check can measure an amount, a count, a hash or a status.
DROP TABLE IF EXISTS release_checks CASCADE;
CREATE TABLE release_checks (
    check_id TEXT NOT NULL,
    check_class TEXT NOT NULL,
    spec_section TEXT NOT NULL,
    table_name TEXT,
    scenario_id TEXT,
    description TEXT NOT NULL,
    value TEXT,
    tolerance TEXT,
    result TEXT NOT NULL,
    dataset_sha256 TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    git_commit TEXT NOT NULL,
    engine_source_sha256 TEXT NOT NULL,
    PRIMARY KEY (check_id)
);
