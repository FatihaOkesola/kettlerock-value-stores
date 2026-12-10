"""Milestone 6: store costs, company costs, capital and cash, on the public test seed.

Every check here is hard: labour, the P&L roll-up, the cash flow (direct equals indirect), the cash floor,
debt, leverage, the balance-sheet identity and the equity roll-forward must hold exactly."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from kettlerock_engine import finance as F

S = F.SCALE


def v(series):
    """Published dollar strings to integer $0.0001."""
    return np.floor(pd.to_numeric(series, errors="coerce").fillna(0).to_numpy() * S + 0.5).astype(np.int64)


@pytest.fixture(scope="module")
def M(finance_components):
    return finance_components["months"].set_index("key")


# ---------------------------------------------------------------- store costs

def test_labour_is_daily_hours_times_hourly_cost(finance_components, params):
    sd = finance_components["store_days"]
    assert (sd.labour.to_numpy() == F.to_v(sd.hours.to_numpy() * sd.hourly_cost.to_numpy())).all()
    closed = ~sd.status.isin(["open", "reduced_hours"])
    assert (sd.hours[closed] == 0).all() and (sd.labour[closed] == 0).all()


def test_reduced_hours_days_carry_the_authored_share_of_fixed_hours(finance_components, params):
    sd = finance_components["store_days"]
    fixed = sd.hours - params.value("SE-10c") * sd.transactions
    full = params.value("SE-10b") * params.value("SE-10a") / 7
    assert np.allclose(fixed[sd.status == "open"], full)
    assert np.allclose(fixed[sd.status == "reduced_hours"], full * params.value("CAL-03"))


def test_wage_rate_is_the_provincial_minimum_wage_times_the_loading(finance_components, params, cfg):
    sd = finance_components["store_days"]
    on = sd[(sd.province == "ON") & (sd.date == date(2024, 10, 1))]
    assert np.allclose(on.hourly_cost, 17.20 * params.value("MAC-08"))
    before = sd[(sd.province == "ON") & (sd.date == date(2024, 9, 30))]
    assert np.allclose(before.hourly_cost, 16.55 * params.value("MAC-08"))


def test_occupancy_accrues_every_day_and_steps_at_renewal(finance_components, tables, cfg):
    sd = finance_components["store_days"]
    ds = tables["dim_store"].set_index("store_id")
    cpi = F.cpi_table(cfg.calibration_sources)
    renewed = 0
    for sid, g in sd.groupby("store_id"):
        s = ds.loc[sid]
        assert len(g) == (g.date.max() - max(date.fromisoformat(s.open_date), g.date.min())).days + 1
        ren = date.fromisoformat(s.lease_term_start)
        after = g[g.date >= ren].occupancy
        assert (after == F.to_v(float(s.annual_occupancy_cost) / F.STORE_YEAR_DAYS)).all() or after.empty
        before = g[g.date < ren]
        if int(s.lease_renewals_taken) >= 1 and g.date.min() < ren <= g.date.max():
            renewed += 1
            prev = (F._add_years(ren, -5) if int(s.lease_renewals_taken) >= 2 else date.fromisoformat(s.open_date))
            c = cpi[{"ON": "Ontario", "QC": "Quebec", "NS": "Nova Scotia", "NB": "New Brunswick"}[s.province]]
            step = c[pd.Period(ren, freq="M")] / c[pd.Period(prev, freq="M")] - 1
            expected = F.to_v(float(s.annual_occupancy_cost) / (1 + step) / F.STORE_YEAR_DAYS)
            assert (before.occupancy == expected).all()
    assert renewed == 9


def test_card_fees_are_the_blended_rate_on_net_sales(finance_components, params):
    sd = finance_components["store_days"]
    expected = np.floor(sd.net_sales * params.value("SE-22") / 100 + 0.5).astype(np.int64)
    assert (sd.card_fees == expected).all()


# ---------------------------------------------------------------- company costs

def test_fixed_company_costs_follow_cpi_and_budgets(finance_components, params, cfg):
    cc = finance_components["company_costs"].assign(fy=lambda d: d.index // 100)
    canada = F.cpi_table(cfg.calibration_sources)["Canada"]
    y = cc.groupby("fy").sum()
    for fy in (2025, 2026):
        ix = F.cpi_index(canada, fy)
        assert abs(y.loc[fy, "dist_fixed"] / S - params.value("CO-10a") * ix) < 0.01
        assert abs(y.loc[fy, "head_office"] / S - params.value("CO-12a") * ix) < 0.01
    assert abs(y.loc[2025, "marketing"] / S - params.value("CO-11a")) < 0.01
    assert abs(y.loc[2026, "marketing"] / S - params.value("CO-11b")) < 0.01
    assert F.cpi_index(canada, 2026) == 1.0


def test_distribution_variable_is_the_rate_on_net_units(finance_components, params):
    sd, cc = finance_components["store_days"], finance_components["company_costs"]
    units = sd.groupby("key").net_units.sum()
    assert (cc.dist_variable == F.to_v(params.value("CO-10b") * units.reindex(cc.index))).all()


def test_pre_opening_in_the_month_before_opening(finance_components, tables, inventory_components):
    po = finance_components["pre_opening"].set_index("store_id")
    months = inventory_components["context"].months
    keys = list(months.key)
    for sid, r in po.iterrows():
        open_d = date.fromisoformat(tables["dim_store"].set_index("store_id").loc[sid].open_date)
        k = F._month_index(months, open_d)
        assert r.key == keys[k - 1]
        assert r.amount == 40_000 * S


# ---------------------------------------------------------------- the P&L

def test_pnl_rolls_up_from_the_detail_tables(actual_history):
    pnl = actual_history["fact_pnl_month"].assign(a=lambda d: v(d.amount))
    sc = actual_history["fact_store_cost_month"]
    cc = actual_history["fact_company_cost_month"]
    inv = actual_history["fact_inventory_month"]
    cat = actual_history["fact_sales_category_day"]
    by = pnl.groupby("account_id").a.sum()
    assert by[["6000", "6100", "6200"]].sum() == v(sc.amount).sum()
    assert by[["7000", "7100", "7200", "8000"]].sum() == v(cc.amount).sum()
    assert by["5000"] + by["5100"] + by["5200"] - by["5300"] == v(inv.cost_of_goods).sum()
    assert by["4000"] - by["4100"] - by["4200"] - by["4300"] == v(cat.net_sales).sum()


def test_net_income_is_the_signed_sum_of_accounts(actual_history, tables):
    pnl = actual_history["fact_pnl_month"].assign(a=lambda d: v(d.amount))
    sign = tables["dim_account"].set_index("account_id").sign
    pnl["s"] = pnl.a * pnl.account_id.map(sign)
    ni = pnl.groupby(["fiscal_year", "fiscal_month"]).s.sum()
    cd = actual_history["fact_cash_debt_month"]
    cd = cd[cd.row_type == "month"].set_index(["fiscal_year", "fiscal_month"])
    assert (ni.reindex(cd.index).to_numpy() == v(cd.net_income)).all()


def test_margin_definitions(M):
    gm = M.net_sales - M.cost_of_goods
    contribution = gm - M.store_labour - M.occupancy - M.other_store_costs
    ebitda = contribution - M.distribution - M.marketing - M.head_office
    assert (ebitda == M.adjusted_ebitda).all()
    assert (M.operating_income == ebitda - M.pre_opening - M.depreciation).all()
    assert (M.net_income == M.operating_income - M.interest_term - M.interest_revolver + M.fx_gain - M.income_tax).all()


def test_tax_is_year_to_date(M, params):
    rate = params.value("CO-09") / 100
    for fy, g in M.groupby(M.index // 100):
        ytd = g.pre_tax_income.cumsum()
        booked = np.floor(rate * np.maximum(ytd, 0) + 0.5).astype(np.int64)
        assert (g.income_tax.cumsum().to_numpy() == booked.to_numpy()).all()
        assert ((g.tax_paid - g.tax_reversal) == g.income_tax).all()
    assert (M.tax_paid >= 0).all() and (M.tax_reversal >= 0).all()


# ---------------------------------------------------------------- cash, debt and the balance sheet

def test_direct_cash_flow_equals_indirect(M):
    indirect = (M.net_income + M.depreciation - (M.inventory - M.open_inventory + M.cost_rounding)
                - (M.deposits - M.open_deposits) + (M.supplier_payables - M.open_supplier_payables)
                + (M.freight_payables - M.open_freight_payables))
    assert (indirect == M.operating_cash_flow).all()


def test_cash_rolls_forward_and_respects_the_floor(M, params):
    flows = M.operating_cash_flow - M.capex_paid - M.term_loan_repaid + M.revolver_drawn - M.revolver_repaid - M.distributions
    assert (M.open_cash + flows == M.cash).all()
    floor_v, limit = F.to_v(params.value("CAP-08")), F.to_v(params.value("CAP-03"))
    assert ((M.cash >= floor_v) | (M.revolver == limit)).all()
    assert ((M.revolver_drawn == 0) | (M.revolver_repaid == 0)).all()
    assert ((M.revolver == 0) | (M.cash == floor_v) | (M.cash < floor_v)).all()   # surplus cash repays the revolver


def test_debt_balances_follow_draws_and_repayments(M, params):
    assert (M.open_revolver + M.revolver_drawn - M.revolver_repaid == M.revolver).all()
    assert (M.open_term_loan - M.term_loan_repaid == M.term_loan).all()
    assert M.open_term_loan.iloc[0] == F.to_v(37_500_000)
    assert M.term_loan.iloc[-1] == F.to_v(32_000_000)
    assert set(M.term_loan_repaid[M.term_loan_repaid > 0].index % 100) <= {3, 6, 9, 12}
    assert (M.revolver <= F.to_v(params.value("CAP-03"))).all()


def test_interest_is_on_opening_balances(M, cfg, params, inventory_components):
    days = inventory_components["context"].days
    keys = inventory_components["context"].month_of_day
    prime = F.prime_daily(cfg.calibration_sources, list(days))
    rs = pd.Series((prime + params.value("CAP-04")) / 100 / 365).groupby(keys).sum()
    assert (M.interest_term == np.floor(M.open_term_loan * rs.reindex(M.index) + 0.5).astype(np.int64)).all()
    assert (M.interest_revolver == np.floor(M.open_revolver * rs.reindex(M.index) + 0.5).astype(np.int64)).all()


def test_leverage_recalculates_and_the_covenant_status(M, params):
    nd = M.term_loan + M.revolver - M.cash
    assert (nd == M.net_debt).all()
    mon = M[M.index >= F.COVENANT_FROM]
    ltm = M.adjusted_ebitda.rolling(12).sum()
    assert (mon.ltm_covenant_ebitda == ltm[mon.index]).all()
    for k, r in mon.iterrows():
        if r.ltm_covenant_ebitda > 0:
            assert r.leverage == r.net_debt / r.ltm_covenant_ebitda
            cap = "CAP-05a" if k < 202612 else "CAP-05b" if k < 202712 else "CAP-05c" if k < 202812 else "CAP-05"
            assert r.covenant_max == params.value(cap)
            assert r.covenant_status == ("pass" if r.leverage <= r.covenant_max else "breach")
            assert r.headroom == r.covenant_max - r.leverage
        else:
            assert r.leverage is None and r.covenant_status.startswith("failed")
    assert (M[M.index < F.COVENANT_FROM].covenant_status == "not yet monitored").all()
    assert set(M[M.covenant_test_month == 1].index % 100) == {3, 6, 9, 12}


def test_balance_sheet_identity_every_month(actual_history):
    cd = actual_history["fact_cash_debt_month"]
    assets = v(cd.cash) + v(cd.inventory) + v(cd.supplier_deposits) + v(cd.construction_in_progress) + v(cd.net_fixed_assets)
    assert (assets == v(cd.total_assets)).all()
    liab = v(cd.supplier_payables) + v(cd.freight_duty_payables) + v(cd.revolver) + v(cd.term_loan)
    assert (liab == v(cd.total_liabilities)).all()
    assert (v(cd.total_assets) == v(cd.total_liabilities) + v(cd.equity)).all()
    nfa = (v(cd.fixed_assets_cost_store) - v(cd.accumulated_depreciation_store)
           + v(cd.fixed_assets_cost_it) - v(cd.accumulated_depreciation_it))
    assert (nfa == v(cd.net_fixed_assets)).all()


def test_equity_rolls_forward_from_the_opening_position(actual_history):
    cd = actual_history["fact_cash_debt_month"]
    assert cd.row_type.iloc[0] == "opening position" and (cd.row_type.iloc[1:] == "month").all()
    e = v(cd.equity)
    roll = e[:-1] + v(cd.net_income)[1:] - v(cd.distributions)[1:] - v(cd.cost_rounding)[1:]
    assert (roll == e[1:]).all()
    assert (v(cd.distributions)[1:] == 0).all()


def test_inventory_on_the_balance_sheet_ties_to_the_inventory_table(actual_history):
    cd = actual_history["fact_cash_debt_month"].iloc[1:]
    inv = actual_history["fact_inventory_month"].assign(c=lambda d: v(d.closing_inventory))
    closing = inv.groupby(["fiscal_year", "fiscal_month"]).c.sum().to_numpy()
    assert (v(cd.inventory) == closing).all()
    opening = v(actual_history["fact_inventory_month"].opening_inventory)[:3].sum()
    assert v(actual_history["fact_cash_debt_month"].inventory)[0] == opening


# ---------------------------------------------------------------- capital

def test_fixed_assets_roll_forward(M, finance_components):
    cost = M.open_cost_store + M.open_cost_it
    assert (M.open_cip + M.capex_paid - M.transferred_to_service == M.cip).all()
    assert (cost + M.transferred_to_service - M.retired_store - M.retired_it == M.cost_store + M.cost_it).all()
    accum = M.open_accum_store + M.open_accum_it
    assert (accum + M.depreciation - M.retired_store - M.retired_it == M.accum_store + M.accum_it).all()
    assert (M.accum_store <= M.cost_store).all() and (M.accum_it <= M.cost_it).all()


def test_new_store_capex_is_spent_in_the_two_months_before_opening(finance_components, inventory_components, tables):
    p = finance_components["projects"]
    months = inventory_components["context"].months
    keys = list(months.key)
    new = p[p.project_type == "new store"]
    for sid, g in new.groupby("store_id"):
        k = F._month_index(months, date.fromisoformat(tables["dim_store"].set_index("store_id").loc[sid].open_date))
        assert set(g.key) <= {keys[k - 2], keys[k - 1]}
    assert new.groupby("store_id").spend.sum().max() == F.to_v(650_000)


def test_covenant_steps_down_only_at_fiscal_year_end_tests(params):
    assert F.covenant_in_force(params, 202512) == F.covenant_in_force(params, 202609) == 6.0
    assert F.covenant_in_force(params, 202612) == F.covenant_in_force(params, 202709) == 4.75
    assert F.covenant_in_force(params, 202712) == F.covenant_in_force(params, 202809) == 4.0
    assert F.covenant_in_force(params, 202812) == params.value("CAP-05") == 3.5


def test_depreciation_full_month_convention():
    vt = F.Vintage(F.IT_ASSETS, F.to_v(70_000), 48, 0, 5)
    assert vt.months_done(4) == 0 and vt.months_done(5) == 1
    total = sum(vt.schedule(n) - vt.schedule(n - 1) for n in range(1, 49))
    assert total == vt.cost
    assert vt.schedule(60) == vt.cost


def test_opening_fixed_assets_are_stated_by_class(finance_components):
    o = finance_components["opening_fixed_assets"]
    for cls in (F.STORE_ASSETS, F.IT_ASSETS):
        cost, accum = o[cls]
        assert cost > 0 and 0 < accum < cost


# ---------------------------------------------------------------- purchases and payables

def test_receipts_equal_goods_taking_ownership(finance_components, inventory_components):
    pf = finance_components["purchase_flows"]["daily"]
    keys = inventory_components["context"].month_of_day
    owned = pd.Series(pf["owned_value"]).groupby(keys).sum()
    for m in inventory_components["ledger"]["months"]:
        assert int(m["rec_v"].sum()) == owned[m["key"]]


def test_fx_gain_is_the_deposit_times_the_rate_change(finance_components, inventory_components):
    po = inventory_components["purchases"]
    ctx = inventory_components["context"]
    start, end = ctx.days[0], ctx.days[-1]
    imp = po[po.imported & po.ship_date.map(lambda d: start <= d <= end)].copy()
    jan = ctx.fx[min(ctx.fx)]
    imp["order_rate"] = imp.order_rate.fillna(jan)
    expected = (0.30 * imp.supplier_value * (imp.ship_rate - imp.order_rate)).sum()
    gain = finance_components["months"].fx_gain.sum() / S
    assert abs(gain - expected) < 0.0001 * len(imp)


def test_payables_and_deposits_are_never_negative(M):
    assert (M.supplier_payables >= 0).all() and (M.freight_payables >= 0).all() and (M.deposits >= 0).all()


def test_opening_domestic_payables_use_only_the_public_start_up_forecast(cfg, params, tables, traffic_components,
                                                                        sales_components, inventory_components,
                                                                        finance_components):
    """Changing every generated sale must leave the opening balance sheet unchanged: no look-ahead."""
    o = finance_components["purchase_flows"]["opening"]
    assert 0 < o["start_up_domestic_payables"] <= o["supplier_payables"]
    ctx = inventory_components["context"]
    ledger = dict(inventory_components["ledger"])
    ledger["emergency_value"] = np.zeros_like(ledger["emergency_value"])
    po = inventory_components["purchases"]
    later = po[po.order_date >= ctx.days[0]]
    again = F.purchase_flows(params, ctx, ledger, po[po.order_date < ctx.days[0]], ctx.days)["opening"]
    assert again["start_up_domestic_payables"] == o["start_up_domestic_payables"]
    assert again["supplier_payables"] == o["supplier_payables"]
    assert len(later) > 0
