-- Trading history (Milestone 3 onward). Loaded from the canonical CSVs in output/csv with COPY (see load_history.sql).
-- Run after 001_structure.sql.
CREATE SCHEMA IF NOT EXISTS kettlerock;
SET search_path TO kettlerock;

-- One row per store per day from the store's opening date to the Q3 FY2027 close, closed days included.
-- trading_status: open, reduced_hours, closed_holiday, closed_remodel, closed_unplanned.
-- items = units sold; items per transaction is calculated in analysis (null on closed days).
DROP TABLE IF EXISTS fact_traffic_day CASCADE;
CREATE TABLE fact_traffic_day (
    date_id INTEGER NOT NULL,
    date DATE NOT NULL,
    store_id TEXT NOT NULL,
    trading_status TEXT NOT NULL,
    transactions INTEGER NOT NULL CHECK (transactions >= 0),
    items INTEGER NOT NULL CHECK (items >= 0),
    PRIMARY KEY (store_id, date_id)
);

-- One row per store, category and day; amounts in dollars.
-- net_sales = gross_sales - discounts - markdowns - returns_value; net_units = units_sold - units_returned.
-- landed_cost_of_units_sold = net units x the item's average cost for the fiscal month (to $0.0001);
-- product_margin = net_sales - landed_cost_of_units_sold. Shrink, write-downs and rebates are company-level
-- (fact_inventory_month).
DROP TABLE IF EXISTS fact_sales_category_day CASCADE;
CREATE TABLE fact_sales_category_day (
    date_id INTEGER NOT NULL,
    date DATE NOT NULL,
    store_id TEXT NOT NULL,
    category_id TEXT NOT NULL,
    category TEXT NOT NULL,
    units_sold INTEGER NOT NULL,
    units_returned INTEGER NOT NULL,
    net_units INTEGER NOT NULL,
    gross_sales NUMERIC(14,2) NOT NULL,
    discounts NUMERIC(14,2) NOT NULL,
    markdowns NUMERIC(14,2) NOT NULL,
    returns_value NUMERIC(14,2) NOT NULL,
    net_sales NUMERIC(14,2) NOT NULL,
    landed_cost_of_units_sold NUMERIC(16,4) NOT NULL,
    product_margin NUMERIC(16,4) NOT NULL,
    PRIMARY KEY (store_id, date_id, category_id)
);

-- One row per store, item and fiscal week in which the item was on sale at the store.
-- average_selling_price = net_sales / net_units, null when net_units = 0.
-- landed_cost_of_units_sold = net units x the item's average cost for the fiscal month (to $0.0001).
DROP TABLE IF EXISTS fact_sales_item_week CASCADE;
CREATE TABLE fact_sales_item_week (
    store_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    fiscal_week INTEGER NOT NULL,
    units_sold INTEGER NOT NULL,
    units_returned INTEGER NOT NULL,
    net_units INTEGER NOT NULL,
    gross_sales NUMERIC(14,2) NOT NULL,
    discounts NUMERIC(14,2) NOT NULL,
    markdowns NUMERIC(14,2) NOT NULL,
    returns_value NUMERIC(14,2) NOT NULL,
    net_sales NUMERIC(14,2) NOT NULL,
    average_selling_price NUMERIC(10,4),
    landed_cost_of_units_sold NUMERIC(16,4) NOT NULL,
    PRIMARY KEY (store_id, product_id, fiscal_year, fiscal_week)
);
