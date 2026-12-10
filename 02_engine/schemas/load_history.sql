-- Load the trading history from the canonical CSVs, then check every table's row count against manifest.csv and
-- the control totals against release_checks.csv (written by the release gate). Run after load_structure.sql,
-- from the 02_engine folder with psql:  psql -d kettlerock -f schemas/load_history.sql
SET search_path TO kettlerock;

\copy fact_traffic_day FROM 'output/csv/fact_traffic_day.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_sales_category_day FROM 'output/csv/fact_sales_category_day.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_sales_item_week FROM 'output/csv/fact_sales_item_week.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_inventory_month FROM 'output/csv/fact_inventory_month.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_store_cost_month FROM 'output/csv/fact_store_cost_month.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_company_cost_month FROM 'output/csv/fact_company_cost_month.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_capex_month FROM 'output/csv/fact_capex_month.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_pnl_month FROM 'output/csv/fact_pnl_month.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_cash_debt_month FROM 'output/csv/fact_cash_debt_month.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_driver_plan FROM 'output/csv/fact_driver_plan.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy fact_macro_month FROM 'output/csv/fact_macro_month.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy ref_assumptions FROM 'output/csv/ref_assumptions.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy dim_capex_project FROM 'output/csv/dim_capex_project.csv' WITH (FORMAT csv, HEADER true, NULL '')
\copy release_checks FROM 'output/csv/release_checks.csv' WITH (FORMAT csv, HEADER true, NULL '')

-- Row counts against the canonical manifest: every gap must be 0
CREATE TEMP TABLE loaded_manifest (file TEXT, sha256 TEXT, rows BIGINT);
\copy loaded_manifest FROM 'output/csv/manifest.csv' WITH (FORMAT csv, HEADER true)
SELECT m.file, m.rows AS manifest_rows, c.loaded_rows, COALESCE(c.loaded_rows, -1) - m.rows AS gap
FROM loaded_manifest m
LEFT JOIN (
          SELECT 'dim_date.csv' AS file, COUNT(*) AS loaded_rows FROM dim_date
UNION ALL SELECT 'dim_holiday.csv', COUNT(*) FROM dim_holiday
UNION ALL SELECT 'dim_market.csv', COUNT(*) FROM dim_market
UNION ALL SELECT 'dim_store.csv', COUNT(*) FROM dim_store
UNION ALL SELECT 'dim_product.csv', COUNT(*) FROM dim_product
UNION ALL SELECT 'fact_cost_history.csv', COUNT(*) FROM fact_cost_history
UNION ALL SELECT 'dim_account.csv', COUNT(*) FROM dim_account
UNION ALL SELECT 'dim_scenario.csv', COUNT(*) FROM dim_scenario
UNION ALL SELECT 'dim_debt_facility.csv', COUNT(*) FROM dim_debt_facility
UNION ALL SELECT 'fact_price_change.csv', COUNT(*) FROM fact_price_change
UNION ALL SELECT 'ref_data_dictionary.csv', COUNT(*) FROM ref_data_dictionary
UNION ALL SELECT 'fact_traffic_day.csv', COUNT(*) FROM fact_traffic_day
UNION ALL SELECT 'fact_sales_category_day.csv', COUNT(*) FROM fact_sales_category_day
UNION ALL SELECT 'fact_sales_item_week.csv', COUNT(*) FROM fact_sales_item_week
UNION ALL SELECT 'fact_inventory_month.csv', COUNT(*) FROM fact_inventory_month
UNION ALL SELECT 'fact_store_cost_month.csv', COUNT(*) FROM fact_store_cost_month
UNION ALL SELECT 'fact_company_cost_month.csv', COUNT(*) FROM fact_company_cost_month
UNION ALL SELECT 'fact_capex_month.csv', COUNT(*) FROM fact_capex_month
UNION ALL SELECT 'fact_pnl_month.csv', COUNT(*) FROM fact_pnl_month
UNION ALL SELECT 'fact_cash_debt_month.csv', COUNT(*) FROM fact_cash_debt_month
UNION ALL SELECT 'fact_driver_plan.csv', COUNT(*) FROM fact_driver_plan
UNION ALL SELECT 'fact_macro_month.csv', COUNT(*) FROM fact_macro_month
UNION ALL SELECT 'ref_assumptions.csv', COUNT(*) FROM ref_assumptions
UNION ALL SELECT 'dim_capex_project.csv', COUNT(*) FROM dim_capex_project
) c USING (file)
ORDER BY m.file;

-- The release report is not part of the canonical dataset (the dataset hash it records cannot include itself),
-- so its row count is checked against its own report_manifest.csv: the gap must be 0
CREATE TEMP TABLE loaded_report_manifest (file TEXT, sha256 TEXT, rows BIGINT);
\copy loaded_report_manifest FROM 'output/csv/report_manifest.csv' WITH (FORMAT csv, HEADER true)
SELECT m.file, m.rows AS manifest_rows, (SELECT COUNT(*) FROM release_checks) AS loaded_rows,
       (SELECT COUNT(*) FROM release_checks) - m.rows AS gap
FROM loaded_report_manifest m;

-- Control totals against the release gate's report: every gap must be 0
SELECT r.check_id, r.table_name, r.description, r.value::NUMERIC AS release_value, x.loaded_value,
       x.loaded_value - r.value::NUMERIC AS gap
FROM release_checks r
JOIN (
          SELECT 'CT-01' AS check_id, SUM(transactions)::NUMERIC AS loaded_value FROM fact_traffic_day
UNION ALL SELECT 'CT-02', SUM(items) FROM fact_traffic_day
UNION ALL SELECT 'CT-03', SUM(net_sales) FROM fact_sales_category_day
UNION ALL SELECT 'CT-04', SUM(net_units) FROM fact_sales_category_day
UNION ALL SELECT 'CT-05', SUM(net_sales) FROM fact_sales_item_week
UNION ALL SELECT 'CT-06', SUM(net_units) FROM fact_sales_item_week
UNION ALL SELECT 'CT-07', SUM(cost_of_goods) FROM fact_inventory_month WHERE scenario_id = 'ACT'
UNION ALL SELECT 'CT-08', (SELECT cash FROM fact_cash_debt_month WHERE scenario_id = 'ACT'
                           ORDER BY fiscal_year DESC, fiscal_month DESC LIMIT 1)
) x USING (check_id)
ORDER BY r.check_id;

-- Reconciliation: items equal category units sold, and category days equal item weeks in total
SELECT
    (SELECT SUM(items) FROM fact_traffic_day) AS traffic_items,
    (SELECT SUM(units_sold) FROM fact_sales_category_day) AS category_units,
    (SELECT SUM(units_sold) FROM fact_sales_item_week) AS item_units,
    (SELECT SUM(net_sales) FROM fact_sales_category_day) AS category_net_sales,
    (SELECT SUM(net_sales) FROM fact_sales_item_week) AS item_net_sales;

-- Reconciliation: landed cost of units sold ties across the three tables, and the inventory roll-forward holds
SELECT
    (SELECT SUM(landed_cost_of_units_sold) FROM fact_sales_category_day) AS category_landed_cost,
    (SELECT SUM(landed_cost_of_units_sold) FROM fact_sales_item_week) AS item_landed_cost,
    (SELECT SUM(landed_cost_of_units_sold) FROM fact_inventory_month) AS inventory_landed_cost,
    (SELECT MAX(ABS(opening_inventory + receipts - landed_cost_of_units_sold - shrink - write_downs - cost_rounding - closing_inventory))
       FROM fact_inventory_month) AS max_roll_forward_gap;

-- Reconciliation: the actual P&L ties to its detail tables (each gap must be 0.0000)
SELECT
    (SELECT SUM(amount) FROM fact_pnl_month WHERE scenario_id = 'ACT' AND account_id IN ('6000', '6100', '6200'))
      - (SELECT SUM(amount) FROM fact_store_cost_month) AS store_cost_gap,
    (SELECT SUM(amount) FROM fact_pnl_month WHERE scenario_id = 'ACT' AND account_id IN ('7000', '7100', '7200', '8000'))
      - (SELECT SUM(amount) FROM fact_company_cost_month) AS company_cost_gap,
    (SELECT SUM(CASE WHEN account_id = '5300' THEN -amount ELSE amount END) FROM fact_pnl_month
      WHERE scenario_id = 'ACT' AND account_id LIKE '5%')
      - (SELECT SUM(cost_of_goods) FROM fact_inventory_month) AS cost_of_goods_gap,
    (SELECT SUM(CASE WHEN account_id = '4000' THEN amount ELSE -amount END) FROM fact_pnl_month
      WHERE scenario_id = 'ACT' AND account_id LIKE '4%')
      - (SELECT SUM(net_sales) FROM fact_sales_category_day) AS net_sales_gap;

-- Reconciliation, every version: net income in the P&L equals net income in the cash and debt table
SELECT p.scenario_id, p.net_income - c.net_income AS net_income_gap
FROM (SELECT scenario_id, SUM(amount * sign) AS net_income
      FROM fact_pnl_month JOIN dim_account USING (account_id) GROUP BY scenario_id) p
JOIN (SELECT scenario_id, SUM(net_income) AS net_income FROM fact_cash_debt_month GROUP BY scenario_id) c
  USING (scenario_id)
ORDER BY p.scenario_id;

-- Reconciliation, every version: the balance sheet balances, cash and equity roll forward, leverage recalculates
SELECT c.scenario_id,
    MAX(ABS(c.total_assets - c.total_liabilities - c.equity)) AS max_balance_sheet_gap,
    MAX(ABS(p.cash + c.net_cash_flow - c.cash)) AS max_cash_roll_gap,
    MAX(ABS(p.equity + c.net_income - c.distributions - c.cost_rounding - c.equity)) AS max_equity_roll_gap,
    MAX(ABS(c.term_loan + c.revolver - c.cash - c.net_debt)) AS max_net_debt_gap,
    MAX(ABS(ROUND(c.net_debt / NULLIF(c.ltm_covenant_ebitda, 0), 4) - c.leverage)) AS max_leverage_gap
FROM fact_cash_debt_month c
JOIN fact_cash_debt_month p
  ON p.scenario_id = c.scenario_id
 AND (p.fiscal_year * 12 + p.fiscal_month) = (c.fiscal_year * 12 + c.fiscal_month) - 1
WHERE c.row_type IN ('month', 'actual', 'plan')
GROUP BY c.scenario_id
ORDER BY c.scenario_id;
