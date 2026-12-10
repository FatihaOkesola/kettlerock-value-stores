"""Milestone 7: the generated plan versions, on the public test seed.

The information firewall, the opening-visibility rule, the growth rules, the forecast equation, the long-range
plan schedule and every plan's accounting identities are hard checks."""
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from kettlerock_engine import plans as P

S = P.SCALE


def v(series):
    return np.floor(pd.to_numeric(series, errors="coerce").fillna(0).to_numpy() * S + 0.5).astype(np.int64)


@pytest.fixture(scope="module")
def published(tables, actual_history):
    return {**tables, **actual_history}


@pytest.fixture(scope="module")
def snaps(cfg, published):
    return {sid: P.make_snapshot(sid, published, cfg) for sid in P.GENERATED}


# ---------------------------------------------------------------- the snapshot

def test_snapshots_hold_nothing_after_their_cut_offs(snaps):
    for sid, s in snaps.items():
        assert max(map(P._d, s.traffic.date)) <= s.actuals_through, sid
        assert max(map(P._d, s.category_day.date)) <= s.actuals_through, sid
        assert s.item_week.week_end.max() <= s.actuals_through, sid
        for t in (s.inventory_month, s.pnl_month, s.store_cost_month, s.cash_debt, s.capex_month):
            assert (t.fiscal_year.astype(int) * 100 + t.fiscal_month.astype(int)).max() <= s.last_actual_key, sid
            assert set(t.scenario_id) == {"ACT"}, sid
        assert max(map(P._d, s.cost_history.effective_date)) <= s.as_of, sid
        m = s.macro
        last_cpi = m["cpi"]["Canada"].index.max().to_timestamp(how="end").date()
        assert last_cpi + timedelta(days=P.CPI_PUBLICATION_DAYS) <= s.as_of, sid
        assert pd.Period(m["usdcad_month"], freq="M").to_timestamp(how="end").date() < s.as_of, sid
        assert m["mpr_date"] <= s.as_of, sid
        assert (m["min_wage"].d <= P._add_months(s.as_of, P.WAGE_KNOWN_MONTHS)).all(), sid


def test_each_version_uses_the_latest_bank_report_published_by_its_as_of_date(snaps):
    used = {sid: s.macro["mpr_date"].isoformat() for sid, s in snaps.items()}
    assert used == {"BUD_FY2026": "2024-10-23", "LRP_2025": "2025-01-29", "BUD_FY2027": "2025-10-29",
                    "FCST_FY2027_Q1": "2026-04-29", "FCST_FY2027_Q2": "2026-07-15"}


def test_opening_visibility(snaps):
    future = lambda sid: set(snaps[sid].stores[snaps[sid].stores.open_d > snaps[sid].actuals_through].store_id)
    assert future("BUD_FY2026") == {"KVS038", "KVS014", "KVS035"}
    assert future("LRP_2025") == {"KVS038", "KVS014", "KVS035"}
    assert future("BUD_FY2027") == {"KVS037", "KVS039", "KVS040", "KVS041", "KVS042"}
    # KVS042 opens on 2027-01-16, in the fiscal month starting 2027-01-03: committed from 2026-01-03
    assert P.commitment_date(snaps["BUD_FY2027"].months, date(2027, 1, 16)) == date(2026, 1, 3)


def test_leases_are_as_they_stood_on_the_as_of_date(snaps, published):
    ds = published["dim_store"].set_index("store_id")
    s = snaps["BUD_FY2026"].stores.set_index("store_id")
    # KVS007 renewed on 2025-08-21, after the FY2026 budget was set: the budget sees the old lease ending then
    assert s.loc["KVS007"].current_lease_end == date(2025, 8, 21)
    assert s.loc["KVS007"].annual_occupancy_now < float(ds.loc["KVS007"].annual_occupancy_cost)


# ---------------------------------------------------------------- the firewall test

@pytest.mark.parametrize("sid", P.GENERATED)
def test_firewall(sid, cfg, params, published, snaps, plan_results, tmp_path):
    """Change every published actual, cost change, store, lease and macro value the version could not have seen,
    rebuild it, and require every output to be identical: P&L, cash and debt, capex, store-months, store costs,
    drivers, assumptions and macro rows."""
    import dataclasses
    snap = snaps[sid]
    bg = plan_results[P.BUDGET_OF[sid]]["growth"] if sid in P.BUDGET_OF else None
    P.perturb_macro_sources(cfg.calibration_sources, snap.as_of, tmp_path / "sources")
    cfg2 = dataclasses.replace(cfg, calibration_sources=tmp_path / "sources")
    again = P.build_version(P.make_snapshot(sid, P.perturb_after_cutoffs(published, snap), cfg2), params, cfg.structure_dir, bg)
    before, after = P.version_outputs(plan_results[sid], cfg, params), P.version_outputs(again, cfg2, params)
    for name in before:
        pd.testing.assert_frame_equal(before[name].reset_index(drop=True), after[name].reset_index(drop=True), obj=name)


def test_the_firewall_perturbation_reaches_every_later_row(published, snaps, cfg, tmp_path):
    """The perturbation itself must touch every row after the cut-offs, item-weeks within the same year included."""
    snap = snaps["FCST_FY2027_Q1"]
    p = P.perturb_after_cutoffs(published, snap)
    dd = published["dim_date"].assign(d=lambda x: x.date.map(P._d))
    week_end = dd.groupby(["fiscal_year", "fiscal_week"]).d.max()
    iw0, iw1 = published["fact_sales_item_week"], p["fact_sales_item_week"]
    late = np.array([week_end[(y, w)] > snap.actuals_through for y, w in zip(iw0.fiscal_year, iw0.fiscal_week)])
    moved = pd.to_numeric(iw0.landed_cost_of_units_sold) != pd.to_numeric(iw1.landed_cost_of_units_sold)
    nonzero = pd.to_numeric(iw0.landed_cost_of_units_sold) != 0
    assert late.sum() > 0 and (moved[late & nonzero.to_numpy()]).all() and not moved[~late].any()
    assert (iw0.fiscal_year[late] == 2027).any()            # weeks later in the same fiscal year are reached
    P.perturb_macro_sources(cfg.calibration_sources, snap.as_of, tmp_path / "s")
    m0 = pd.read_csv(cfg.calibration_sources / "boc_mpr_cpi_projections.csv")
    m1 = pd.read_csv(tmp_path / "s" / "boc_mpr_cpi_projections.csv")
    later = pd.to_datetime(m0.report_date).dt.date > snap.as_of
    assert later.any() and (m0.cpi_inflation_pct[later] != m1.cpi_inflation_pct[later]).all()


def test_plans_never_read_sealed_values():
    src = (P.__file__)
    text = open(src, encoding="utf-8").read()
    for forbidden in ("read_sealed", "sealed_world", "verify_seal", "SEED_FILE", "draw_world", "from .world", "from .traffic import build_traffic"):
        assert forbidden not in text, forbidden


# ---------------------------------------------------------------- growth rules

def test_fy2026_budget_uses_the_public_rate_fallback(plan_results, params):
    r = plan_results["BUD_FY2026"]
    assert r["observed"]["quarters"] == 0
    assert r["growth"].trx == params.value("GR-01") / 100 and r["growth"].ticket == params.value("GR-02") / 100
    assert "fallback" in r["growth"].source
    assert set(r["store_months"][r["store_months"].kind == "estimate"].method) == {"public shape x observed level"}


def test_fy2027_budget_uses_observed_comparable_growth(plan_results):
    r = plan_results["BUD_FY2027"]
    assert r["observed"]["quarters"] >= P.MIN_COMP_QUARTERS
    assert r["growth"].trx == r["observed"]["trx"] and r["growth"].ticket == r["observed"]["ticket"]


def test_lrp_uses_public_rates(plan_results, params):
    g = plan_results["LRP_2025"]["growth"]
    assert (g.trx, g.ticket) == (params.value("GR-01") / 100, params.value("GR-02") / 100)


@pytest.mark.parametrize("sid,w", [("FCST_FY2027_Q1", 0.25), ("FCST_FY2027_Q2", 0.50)])
def test_forecast_equation(sid, w, plan_results):
    r, b = plan_results[sid], plan_results["BUD_FY2027"]["growth"]
    o = r["observed"]
    assert o["weight"] == w
    assert r["growth"].trx == pytest.approx(w * o["trx"] + (1 - w) * b.trx, abs=1e-15)
    assert r["growth"].ticket == pytest.approx(w * o["ticket"] + (1 - w) * b.ticket, abs=1e-15)
    # actual months are never grown: no forecast store-month falls on or before the actuals-through month
    assert r["store_months"].key.min() > r["snapshot_cut"][2]


def test_forecasts_carry_the_actual_months_unchanged(history):
    pnl = history["fact_pnl_month"]
    act = pnl[(pnl.scenario_id == "ACT") & (pnl.fiscal_year == 2027)].set_index(["fiscal_month", "entity_id", "account_id"]).amount
    for sid, last in (("FCST_FY2027_Q1", 3), ("FCST_FY2027_Q2", 6)):
        f = pnl[(pnl.scenario_id == sid) & (pnl.fiscal_month <= last)].set_index(["fiscal_month", "entity_id", "account_id"]).amount
        assert len(f) and (f == act.reindex(f.index)).all(), sid


# ---------------------------------------------------------------- the long-range plan

def test_lrp_schedule(plan_results):
    st = plan_results["LRP_2025"]["stores"]
    new = st[st.store_id.str.startswith("LRP")]
    counts = new.assign(fy=new.open_d.map(lambda d: 2027 if d <= date(2027, 1, 30) else 2028 if d <= date(2028, 1, 29)
                                          else 2029 if d <= date(2029, 2, 3) else 2030)).groupby(["fy", "province"]).size()
    assert counts.to_dict() == {(2027, "ON"): 4, (2027, "QC"): 1, (2028, "ON"): 5, (2028, "QC"): 1,
                                (2029, "ON"): 4, (2029, "QC"): 2, (2030, "ON"): 5, (2030, "QC"): 1}
    atl = st.province.isin(["NS", "NB"]).sum()
    assert len(st) == 60 and (st.province == "ON").sum() == 44 and (st.province == "QC").sum() == 14 and atl == 2


# ---------------------------------------------------------------- accounting identities, every version

def test_plan_balance_sheets_roll_forward(history):
    cd = history["fact_cash_debt_month"]
    for sid in P.GENERATED:
        c = cd[cd.scenario_id == sid].sort_values(["fiscal_year", "fiscal_month"])
        assert (v(c.total_assets) == v(c.total_liabilities) + v(c.equity)).all(), sid
        plan = c.row_type.to_numpy() == "plan"
        prev_cash, prev_eq = v(c.cash)[:-1], v(c.equity)[:-1]
        assert (prev_cash[plan[1:]] + v(c.net_cash_flow)[1:][plan[1:]] == v(c.cash)[1:][plan[1:]]).all(), sid
        assert (prev_eq[plan[1:]] + v(c.net_income)[1:][plan[1:]] == v(c.equity)[1:][plan[1:]]).all(), sid
        assert ((v(c.cash) >= 2_000_000 * S) | (v(c.revolver) == 15_000_000 * S))[plan].all(), sid


def test_plan_net_income_ties_to_the_pnl(history, tables):
    sign = tables["dim_account"].set_index("account_id").sign
    pnl = history["fact_pnl_month"].assign(a=lambda d: v(d.amount))
    cd = history["fact_cash_debt_month"]
    for sid in P.GENERATED:
        p = pnl[pnl.scenario_id == sid]
        ni = (p.a * p.account_id.map(sign)).sum()
        assert ni == v(cd[cd.scenario_id == sid].net_income).sum(), sid


def test_plan_covenant_uses_the_schedule(history, params):
    cd = history["fact_cash_debt_month"]
    c = cd[cd.row_type == "plan"]
    for r in c.itertuples():
        assert float(r.covenant_max) == P.covenant_in_force(params, r.fiscal_year * 100 + r.fiscal_month)


# ---------------------------------------------------------------- macro outlook

def test_cpi_path_reconciles_to_the_reported_annual_averages(snaps):
    for sid, s in snaps.items():
        path = P.cpi_path(s.macro, pd.Period("2029-12", freq="M"))
        chk = P.cpi_annual_check(s.macro, path)
        assert len(chk), sid
        assert ((chk.path_pct - chk.reported_pct).abs() <= 0.5).all(), (sid, chk)


def test_macro_rows_are_tagged_by_provenance(history):
    m = history["fact_macro_month"]
    assert set(m.value_type) == {"observed", "outlook", "authored"}
    plan = m[m.scenario_id != "ACT"]
    for sid, g in plan.groupby("scenario_id"):
        as_of = pd.Period(g.as_of_date.iat[0], freq="M")
        assert (g[g.value_type == "observed"].period.map(lambda x: pd.Period(x, freq="M")) <= as_of).all(), sid
        assert set(g[(g.series == "usdcad") & (g.value_type != "observed")].source_id) == {"PV-07"}, sid
        assert set(g[(g.series == "prime_rate") & (g.value_type != "observed")].source_id) == {"PV-08"}, sid
    act = m[m.scenario_id == "ACT"]
    assert set(act.value_type) == {"observed"} and (act.as_of_date != "").all()


def test_assumptions_cover_every_version(history):
    a = history["ref_assumptions"]
    assert set(a.assumption_set_id) == {f"AS_{sid}" for sid in P.GENERATED}
    for sid in P.GENERATED:
        ids = set(a[a.assumption_set_id == f"AS_{sid}"].assumption_id)
        assert {"PV-02a", "PV-02b", "PV-07", "PV-08", "PV-09", "PV-10", "PV-14", "PV-15"} <= ids, sid


def test_the_firewall_comparison_would_catch_a_leak(cfg, params, published, snaps, plan_results, tmp_path):
    """Control: changing data the version does see (visible traffic and visible CPI) must change its outputs, so
    an identical rebuild in the firewall test means the hidden data truly had no effect."""
    import dataclasses
    sid = "BUD_FY2027"
    snap = snaps[sid]
    p = {k: v.copy() for k, v in published.items()}
    t = p["fact_traffic_day"]
    seen = t.date.map(P._d) <= snap.actuals_through
    t.loc[seen, "transactions"] = (t.loc[seen, "transactions"] * 1.05).round().astype(t.transactions.dtype)
    src = tmp_path / "sources"
    P.perturb_macro_sources(cfg.calibration_sources, date(2000, 1, 1), src)      # every month counts as later
    cfg2 = dataclasses.replace(cfg, calibration_sources=src)
    again = P.build_version(P.make_snapshot(sid, p, cfg2), params, cfg.structure_dir)
    before, after = P.version_outputs(plan_results[sid], cfg, params), P.version_outputs(again, cfg2, params)
    for name in ("pnl", "cash", "store_months", "drivers", "macro", "assumptions"):
        assert not before[name].reset_index(drop=True).equals(after[name].reset_index(drop=True)), name


def test_forecasts_keep_last_years_seasonal_lines(plan_results, snaps):
    """PV-03: markdowns and write-downs in forecast months use last year's same-month rate, unscaled, so a miss in
    one seasonal window is not extrapolated to the next."""
    for sid in ("FCST_FY2027_Q1", "FCST_FY2027_Q2"):
        act = P.actual_rates(snaps[sid]).set_index(["key", "category_id"])
        for k in plan_results[sid]["plan_keys"]:
            for c in P.CATS:
                ly = act.loc[(k - 100, c)]
                for col in P.SEASON_LINES:
                    expected = ly[col] / ly.net_sales if ly.net_sales else 0.0
                    assert plan_results[sid]["rates"][k]["ratios"][c][col] == pytest.approx(expected, rel=1e-12), (sid, k, c, col)


def test_lrp_fixed_costs_reproduce_fy2026_and_scale_with_stores(plan_results, published, params):
    """PV-17: per-store-day rates reproduce the FY2026 base-world totals, step up with planned trading stores,
    and leave the per-unit distribution rate alone; budgets keep the company totals."""
    dd = published["dim_date"]
    fy26 = pd.to_datetime(dd[dd.fiscal_year == 2026].date).dt.date
    start, end = fy26.min(), fy26.max()
    opens = [date.fromisoformat(str(o)) for o in published["dim_store"].open_date]
    store_days = sum(max(0, (end - max(start, o)).days + 1) for o in opens if o <= end)
    assert abs(params.value("CO-12b") * store_days - params.value("CO-12a")) < 1.0
    assert abs(params.value("CO-10c") * store_days - params.value("CO-10a")) < 1.0

    r = plan_results["LRP_2025"]
    cpi = r["cpi"]["Canada"]
    jan = lambda fy: cpi[pd.Period(f"{fy - 1}-01", freq="M")] / cpi[pd.Period("2025-01", freq="M")]
    sdays = r["store_costs"].groupby("key").store_days.sum()
    by_year = {}
    for k in r["plan_keys"]:
        co = r["company_costs"][k]
        fixed_dist = params.value("CO-10c") * sdays[k] * jan(k // 100)
        assert co["head_office"] == pytest.approx(params.value("CO-12b") * sdays[k] * jan(k // 100), rel=1e-9)
        variable = co["dist"] - fixed_dist
        assert variable == pytest.approx(params.value("CO-10b") * co["net_units"], rel=1e-9)
        by_year.setdefault(k // 100, [0.0, 0.0])
        by_year[k // 100][0] += co["head_office"] / jan(k // 100)
        by_year[k // 100][1] += sdays[k]
    first, last = min(by_year), max(by_year)
    # real (CPI-deflated) head office grows exactly in line with trading store-days
    assert by_year[last][0] / by_year[first][0] == pytest.approx(by_year[last][1] / by_year[first][1], rel=1e-9)
    assert by_year[last][1] > 1.5 * by_year[first][1]

    b = plan_results["BUD_FY2027"]
    bcpi = b["cpi"]["Canada"]
    bjan = bcpi[pd.Period("2026-01", freq="M")] / bcpi[pd.Period("2025-01", freq="M")]
    ho = sum(b["company_costs"][k]["head_office"] for k in b["plan_keys"])
    assert ho == pytest.approx(params.value("CO-12a") * bjan, rel=1e-6)
