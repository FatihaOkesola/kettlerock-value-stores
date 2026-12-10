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

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kettlerock_engine.config import load_config, ENGINE_ROOT          # noqa: E402
from kettlerock_engine.params import Params                            # noqa: E402
from kettlerock_engine.build import build_structure                    # noqa: E402
from kettlerock_engine.world import draw_world, seed_from_hex          # noqa: E402
from kettlerock_engine.traffic import build_traffic, read_sealed       # noqa: E402
from kettlerock_engine.sales import generate_sales                     # noqa: E402
from kettlerock_engine import inventory as INV
from kettlerock_engine import metrics as M                         # noqa: E402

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
    return {"test_seed": k, **M.inventory_metrics(tables, f, s, i, sb)}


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
