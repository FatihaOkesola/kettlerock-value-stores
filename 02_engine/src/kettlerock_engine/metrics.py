"""World metrics shared by the 100-seed validation tools and the release gate, so the real world is measured
exactly as the test seeds were."""
from datetime import date

import numpy as np
import pandas as pd

from . import finance as FIN
from . import inventory as INV
from .traffic import read_sealed


def inventory_metrics(tables, f, s, i, sealed_bytes) -> dict:
    """Milestone 5 measures: bands, emergency receipts, negative stock and the seasonal counterfactual."""
    ev = read_sealed(sealed_bytes).events
    ctx, L = i["context"], i["ledger"]
    rows = (s["gross"].astype(np.int64) - s["discount"] - s["markdown"] - s["returns"]).sum(axis=1) / 100
    ns = np.zeros(len(ctx.days))
    np.add.at(ns, pd.Index(ctx.days).get_indexer(f.date.to_numpy()), rows)
    m = INV.fy_metrics(ctx, L, ns)
    m25 = INV.fy_metrics(ctx, L, ns, 2025)
    M25 = [x for x in L["months"] if x["key"] // 100 == 2025]
    miss = ev[ev.type == "seasonal_sell_through_miss"]
    miss_fy25 = bool(len(miss)) and miss.window_start.min() < "2025-02-02"
    e25 = INV.emergency_summary(ctx, L, 202504)
    e26 = INV.emergency_summary(ctx, L, 202601)
    cf = INV.seasonal_counterfactual(ctx, L, i["sold"], i["returned"])
    po = L["orders"]
    f3 = set(po[(po.kind == "seasonal") & (po.method == "F3")].window)
    cf3 = cf[cf.window.isin(f3)]
    return {"fy2026_turns": m["turns"], "fy2026_holiday_build": m["holiday_build"],
            "fy2026_shrink_pct_sales": m["shrink_pct_sales"], "fy2026_gross_margin_pct": m["gross_margin_pct"],
            "fy2026_imported_share_pct": m["imported_share_pct"],
            "fy2025_gross_margin_pct": m25["gross_margin_pct"],
            "fy2025_less_fy2026_gross_margin_pts": m25["gross_margin_pct"] - m["gross_margin_pct"],
            "fy2025_emergency_share_pct": 100 * sum(x["rec_em_v"].sum() for x in M25) / sum(x["rec_v"].sum() for x in M25),
            "fy2025_write_downs": sum(x["wo_v"].sum() for x in M25) / INV.SCALE,
            "seasonal_miss_in_fy2025": miss_fy25,
            "emergency_share_pct_from_fy2026": e26["emergency_share_pct"],
            "emergency_item_month_pct_from_fy2026": e26["item_month_share_pct"],
            "emergency_share_pct_from_fy2025_q2": e25["emergency_share_pct"],
            "emergency_item_month_pct_from_fy2025_q2": e25["item_month_share_pct"],
            "negative_stock_days": int((L["on_hand"] < 0).sum()),
            "counterfactual_items_with_stock_out_pct_history_windows": 100 * (cf3.stock_out_weeks > 0).mean(),
            "counterfactual_unmet_pct_history_windows": 100 * cf3.unmet_units.sum() / cf3.net_units_sold.sum(),
            "counterfactual_unmet_pct_start_up_windows":
                100 * cf[~cf.window.isin(f3)].unmet_units.sum() / cf[~cf.window.isin(f3)].net_units_sold.sum()}


def finance_metrics(tables, f, s, i, r) -> dict:
    """Milestone 6 measures: cost shares, store contribution, adjusted EBITDA, leverage and covenant results."""
    M = r["months"].assign(fy=lambda d: d.key // 100)
    y = M.groupby("fy")[["net_sales", "cost_of_goods", "store_labour", "occupancy", "other_store_costs",
                         "adjusted_ebitda", "net_income"]].sum()
    pct = lambda col, fy: 100 * y.loc[fy, col] / y.loc[fy, "net_sales"]
    contrib = lambda fy: pct("net_sales", fy) - pct("cost_of_goods", fy) - pct("store_labour", fy) \
        - pct("occupancy", fy) - pct("other_store_costs", fy)
    # mature stores: open three years or more at the start of FY2026; the store's cost of goods is its landed
    # cost of units sold scaled by the company's FY2026 ratio of cost of goods to landed cost of units sold
    sd = r["store_days"].assign(fy=lambda d: d.key // 100)
    lc = INV.landed_cost_rows(i["context"], i["ledger"], f, s).sum(axis=1)
    sd["lc"] = lc
    fy26 = sd[sd.fy == 2026]
    inv26 = r["inventory_by_month"].loc[[k for k in r["inventory_by_month"].index if k // 100 == 2026]]
    ratio = (inv26.lcus + inv26.shrink + inv26.write_downs - inv26.rebates).sum() / inv26.lcus.sum()
    ds = tables["dim_store"].set_index("store_id")
    mature = [sid for sid in fy26.store_id.unique() if date.fromisoformat(ds.loc[sid].open_date) <= date(2022, 2, 1)]
    g = fy26[fy26.store_id.isin(mature)].groupby("store_id")[["net_sales", "lc", "labour", "occupancy", "other_store"]].sum()
    g["contrib"] = g.net_sales - g.lc * ratio - g.labour - g.occupancy - g.other_store
    tested = M[M.covenant_test_month == 1]
    lev = M.set_index("key").leverage
    return {
            "fy2026_net_sales": y.loc[2026, "net_sales"] / FIN.SCALE,
            "fy2026_store_labour_pct": pct("store_labour", 2026), "fy2026_occupancy_pct": pct("occupancy", 2026),
            "fy2026_other_store_costs_pct": pct("other_store_costs", 2026),
            "fy2026_store_contribution_pct": contrib(2026),
            "fy2026_mature_store_labour_pct": 100 * g.labour.sum() / g.net_sales.sum(),
            "fy2026_mature_store_contribution_pct": 100 * g.contrib.sum() / g.net_sales.sum(),
            "fy2025_adjusted_ebitda_pct": pct("adjusted_ebitda", 2025),
            "fy2026_adjusted_ebitda_pct": pct("adjusted_ebitda", 2026),
            "fy2026_adjusted_ebitda": y.loc[2026, "adjusted_ebitda"] / FIN.SCALE,
            "leverage_q4_fy2025": lev[202512], "leverage_q4_fy2026": lev[202612], "leverage_q3_fy2027": lev[202709],
            "covenant_tests": len(tested), "covenant_tests_failed": int((tested.covenant_status != "pass").sum()),
            "covenant_tests_failed_fy2025": int((tested[tested.key // 100 == 2025].covenant_status != "pass").sum()),
            "covenant_tests_failed_fy2026": int((tested[tested.key // 100 == 2026].covenant_status != "pass").sum()),
            "covenant_tests_failed_from_fy2027": int((tested[tested.key >= 202701].covenant_status != "pass").sum()),
            **{f"breach_{q}": int(tested.set_index("key").covenant_status.get(q, "pass") != "pass")
               for q in (202512, 202603, 202606, 202609, 202612, 202703, 202706, 202709)},
            "first_breach": (int(tested[tested.covenant_status != "pass"].key.min())
                             if (tested.covenant_status != "pass").any() else 0),
            "months_above_internal_policy": int((M.internal_policy_met == 0).sum()),
            "max_revolver": M.revolver.max() / FIN.SCALE, "liquidity_shortfall_months": int(M.liquidity_shortfall.sum()),
            "cash_floor_shortfall_months": int(M.cash_floor_shortfall.sum()),
            "opening_equity": r["opening"]["equity"] / FIN.SCALE, "closing_equity": M.equity.iloc[-1] / FIN.SCALE}
