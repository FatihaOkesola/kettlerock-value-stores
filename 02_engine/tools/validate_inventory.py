"""Milestone 5 calibration and validation records, kept separate:

1. Base-world calibration: solves the cover target (IN-05) and the shrink unit rate (IN-12) on the FY2026
   base world (the public plan, no events, no noise) and writes validation/inventory_base_world.csv.
2. Seed validation: runs 100 independent public test seeds at the frozen values and writes one row per seed
   to validation/inventory_seed_validation.csv. The private seed is never used.

Run from the 02_engine folder:  python tools/validate_inventory.py
"""
import hashlib
import sys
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

N_SEEDS = 100
OUT = ENGINE_ROOT / "validation"
cfg = load_config()
params = Params(cfg.calibrated_parameters, cfg.calibrated_vectors)
tables = build_structure(cfg)
_plan = None


def test_seed(k: int) -> str:
    return hashlib.sha256(f"kettlerock-validation-{k}".encode()).hexdigest()


def one_seed(k: int) -> dict:
    global _plan
    seed = test_seed(k)
    sb = draw_world(seed, params, tables)
    f = build_traffic(cfg, params, tables, seed, sb, keep_components=True)
    s = generate_sales(cfg, params, tables, f, seed, sb)
    ev = read_sealed(sb).events
    i = INV.generate_inventory(cfg, params, tables, f, s, seed_from_hex(seed), ev, plan=_plan)
    _plan = _plan or i["context"].plan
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
    return {"test_seed": k, "fy2026_turns": m["turns"], "fy2026_holiday_build": m["holiday_build"],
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


def base_world() -> pd.DataFrame:
    seed = test_seed(0)
    sb = draw_world(seed, params, tables)
    f = build_traffic(cfg, params, tables, seed, sb, keep_components=True)
    s = generate_sales(cfg, params, tables, f, seed, sb)
    i = INV.generate_inventory(cfg, params, tables, f, s, seed_from_hex(seed), read_sealed(sb).events.iloc[0:0])
    r = INV.calibrate_base_world(i["context"], params)
    return pd.DataFrame([{"measure": k, "value": round(float(v), 6)} for k, v in r.items()])


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    b = base_world()
    b.to_csv(OUT / "inventory_base_world.csv", index=False, lineterminator="\n")
    print(b.to_string(index=False))
    with Pool(2) as p:
        d = pd.DataFrame(p.map(one_seed, range(N_SEEDS)))
    d.round(6).to_csv(OUT / "inventory_seed_validation.csv", index=False, lineterminator="\n")
    print(d.describe().T[["mean", "min", "50%", "max"]].round(3).to_string())
