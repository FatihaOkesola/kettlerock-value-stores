-- Load the trading history from the canonical CSVs, then check row counts against manifest.csv.
-- Run from the 02_engine folder with psql:  psql -d kettlerock -f schemas/load_history.sql
SET search_path TO kettlerock;

\copy fact_traffic_day FROM 'output/csv/fact_traffic_day.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_sales_category_day FROM 'output/csv/fact_sales_category_day.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_sales_item_week FROM 'output/csv/fact_sales_item_week.csv' WITH (FORMAT csv, HEADER true, NULL '')

-- Post-load check: each count must equal the rows column in output/csv/manifest.csv
SELECT 'fact_traffic_day' AS table_name, COUNT(*) AS loaded_rows FROM fact_traffic_day
UNION ALL SELECT 'fact_sales_category_day', COUNT(*) FROM fact_sales_category_day
UNION ALL SELECT 'fact_sales_item_week', COUNT(*) FROM fact_sales_item_week;

-- Reconciliation: items equal category units sold, and category days equal item weeks in total
SELECT
    (SELECT SUM(items) FROM fact_traffic_day) AS traffic_items,
    (SELECT SUM(units_sold) FROM fact_sales_category_day) AS category_units,
    (SELECT SUM(units_sold) FROM fact_sales_item_week) AS item_units,
    (SELECT SUM(net_sales) FROM fact_sales_category_day) AS category_net_sales,
    (SELECT SUM(net_sales) FROM fact_sales_item_week) AS item_net_sales;
