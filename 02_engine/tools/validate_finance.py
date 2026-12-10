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
from kettlerock_engine import finance as FIN
from kettlerock_engine import metrics as MET                           # noqa: E402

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
    return {"test_seed": k, **MET.finance_metrics(tables, f, s, i, r)}


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    b = base_world()
    b.to_csv(OUT / "finance_base_world.csv", index=False, lineterminator="\n")
    print(b.to_string(index=False))
    with Pool(2) as p:
        d = pd.DataFrame(p.map(one_seed, range(N_SEEDS)))
    d.round(6).to_csv(OUT / "finance_seed_validation.csv", index=False, lineterminator="\n")
    print(d.describe().T[["mean", "min", "50%", "max"]].round(3).to_string())
