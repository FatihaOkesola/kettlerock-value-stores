-- Cost of goods and inventory (Milestone 5). Loaded from the canonical CSVs in output/csv with COPY (see load_history.sql).
-- Run after 002_history.sql.
CREATE SCHEMA IF NOT EXISTS kettlerock;
SET search_path TO kettlerock;

-- One row per version, fiscal month and category; amounts at landed cost, in dollars to $0.0001.
-- closing_inventory = opening_inventory + receipts - landed_cost_of_units_sold - shrink - write_downs - cost_rounding.
-- emergency_receipts and in_transit are "of which" amounts within receipts and closing_inventory.
-- cost_of_goods = landed_cost_of_units_sold + shrink + write_downs - supplier_rebates.
-- cost_rounding is a reconciliation adjustment that makes the rounded rows tie exactly; it is not part of
-- cost of goods, gross margin or landed cost.
DROP TABLE IF EXISTS fact_inventory_month CASCADE;
CREATE TABLE fact_inventory_month (
    scenario_id TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    fiscal_month INTEGER NOT NULL,
    category_id TEXT NOT NULL,
    category TEXT NOT NULL,
    opening_inventory NUMERIC(16,4) NOT NULL,
    receipts NUMERIC(16,4) NOT NULL,
    emergency_receipts NUMERIC(16,4) NOT NULL,
    landed_cost_of_units_sold NUMERIC(16,4) NOT NULL,
    shrink NUMERIC(16,4) NOT NULL,
    write_downs NUMERIC(16,4) NOT NULL,
    cost_rounding NUMERIC(16,4) NOT NULL,
    closing_inventory NUMERIC(16,4) NOT NULL,
    in_transit NUMERIC(16,4) NOT NULL,
    supplier_rebates NUMERIC(16,4) NOT NULL,
    cost_of_goods NUMERIC(16,4) NOT NULL,
    PRIMARY KEY (scenario_id, fiscal_year, fiscal_month, category_id)
);
