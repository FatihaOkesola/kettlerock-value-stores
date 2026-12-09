"""Milestone 6 calibration and validation records, kept separate:

1. Base-world anchors: the FY2026 base-world net sales and net units from which the fixed distribution and
   head-office costs, the distribution rate per net unit and the fixed other store costs (SE-23) were set,
   and each fiscal year's marketing budget from the public plan. Writes validation/finance_base_world.csv and
   checks every value against calibrated_parameters.csv.
2. Seed validation: runs 100 independent public test seeds and writes one row per seed to
   validation/finance_seed_validation.csv. The private seed is never used.

Run from the 02_engine folder:  python tools/validate_finance.py
"""
import hashlib
import sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kettlerock_engine.config import load_config, ENGINE_ROOT          # noqa: E402
from kettlerock_engine.params import Params                            # noqa: E402
from kettlerock_engine.build import build_structure                    # noqa: E402
from kettlerock_engine.world import draw_world, seed_from_hex          # noqa: E402
from kettlerock_engine.traffic import build_traffic, read_sealed       # noqa: E402
from kettlerock_engine.sales import generate_sales                     # noqa: E402
from kettlerock_engine import inventory as INV                         # noqa: E402
from kettlerock_engine import finance as FIN                           # noqa: E402

N_SEEDS = 100
OUT = ENGINE_ROOT / "validation"
cfg = load_config()
params = Params(cfg.calibrated_parameters, cfg.calibrated_vectors)
tables = build_structure(cfg)
_plan = None


def test_seed(k: int) -> str:
    return hashlib.sha256(f"kettlerock-validation-{k}".encode()).hexdigest()


def base_world() -> pd.DataFrame:
    seed = test_seed(0)
    sb = draw_world(seed, params, tables)
    f = build_traffic(cfg, params, tables, seed, sb, keep_components=True)
    s = generate_sales(cfg, params, tables, f, seed, sb)
    i = INV.generate_inventory(cfg, params, tables, f, s, seed_from_hex(seed), read_sealed(sb).events.iloc[0:0])
    ctx = i["context"]
    sold, returned, ns = INV.base_world_demand(ctx, params)
    fy = np.array([k // 100 for k in ctx.month_of_day])
    ns26, nu26 = ns[fy == 2026].sum(), (sold - returned)[fy == 2026].sum()
    dd = tables["dim_date"]
    rows = [("fy2026_base_world_net_sales", ns26, None), ("fy2026_base_world_net_units", nu26, None),
            ("distribution_fixed_fy2026", params.value("CO-02") * params.value("CO-01") / 100 * ns26, "CO-10a"),
            ("distribution_rate_per_net_unit", (1 - params.value("CO-02")) * params.value("CO-01") / 100 * ns26 / nu26, "CO-10b"),
            ("head_office_fy2026", params.value("CO-04") / 100 * ns26, "CO-12a"),
            ("fixed_other_store_costs_per_sq_ft", (params.value("SE-12") - params.value("SE-22")) / 100
             * params.value("SE-03") / params.value("SE-01"), "SE-23")]
    for y, pid in ((2025, "CO-11a"), (2026, "CO-11b"), (2027, "CO-11c")):
        d = dd[dd.fiscal_year == y]
        trx = INV.public_transactions(params, tables, date.fromisoformat(d.date.min()), date.fromisoformat(d.date.max()))
        rows.append((f"marketing_budget_fy{y}", params.value("CO-03") / 100 * trx.sum() * params.value("SE-06"), pid))
    out = pd.DataFrame(rows, columns=["measure", "value", "parameter_id"])
    out["value_in_parameter_file"] = out.parameter_id.map(lambda p: params.value(p) if isinstance(p, str) else np.nan)
    for _, r in out.dropna(subset=["parameter_id"]).iterrows():
        decimals = len(str(r.value_in_parameter_file).split(".")[-1])
        if round(r.value, decimals) != r.value_in_parameter_file:
            raise AssertionError(f"{r.parameter_id}: {r.value} does not round to {r.value_in_parameter_file}")
    return out


def one_seed(k: int) -> dict:
    global _plan
    seed = test_seed(k)
    sb = draw_world(seed, params, tables)
    f = build_traffic(cfg, params, tables, seed, sb, keep_components=True)
    s = generate_sales(cfg, params, tables, f, seed, sb)
    i = INV.generate_inventory(cfg, params, tables, f, s, seed_from_hex(seed), read_sealed(sb).events, plan=_plan)
    _plan = _plan or i["context"].plan
    r = FIN.generate_finance(cfg, params, tables, f, s, i)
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
    return {"test_seed": k,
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


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    b = base_world()
    b.to_csv(OUT / "finance_base_world.csv", index=False, lineterminator="\n")
    print(b.to_string(index=False))
    with Pool(2) as p:
        d = pd.DataFrame(p.map(one_seed, range(N_SEEDS)))
    d.round(6).to_csv(OUT / "finance_seed_validation.csv", index=False, lineterminator="\n")
    print(d.describe().T[["mean", "min", "50%", "max"]].round(3).to_string())
