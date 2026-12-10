"""Milestone 7 validation record: the CPI outlook of each generated plan version against the Bank of Canada's
annual projections. For each version, the interpolated monthly path (PV-09) is averaged by calendar year and
compared with the annual CPI inflation the report it used published. Writes validation/plans_cpi_check.csv.
Second record: the long-range plan's fixed costs per trading store-day (PV-17). The FY2026 base-world trading
store-days times CO-12b and CO-10c must reproduce CO-12a and CO-10a; the planned trading store-days by fiscal
year show how far the support costs step up in real terms. Writes validation/plans_lrp_fixed_cost_check.csv.
Both records are seed-independent: they use only published data and the store structure.

Run from the 02_engine folder:  python tools/validate_plans.py
"""
import sys
from pathlib import Path

from datetime import timedelta

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kettlerock_engine.config import load_config, ENGINE_ROOT      # noqa: E402
from kettlerock_engine import plans as P                           # noqa: E402
from kettlerock_engine.calendar import build_dim_date              # noqa: E402
from kettlerock_engine.params import Params                        # noqa: E402

if __name__ == "__main__":
    cfg = load_config()
    dim = pd.read_csv(cfg.structure_dir / "scenarios.csv").set_index("scenario_id")
    rows = []
    for sid in P.GENERATED:
        as_of = P._d(dim.loc[sid].as_of_date)
        m = P.macro_snapshot(cfg.calibration_sources, as_of)
        chk = P.cpi_annual_check(m, P.cpi_path(m, pd.Period("2029-12", freq="M")))
        chk.insert(0, "scenario_id", sid)
        chk.insert(1, "as_of_date", as_of.isoformat())
        rows.append(chk)
    out = pd.concat(rows, ignore_index=True)
    out["gap_pts"] = out.path_pct - out.reported_pct
    out = out.round({"path_pct": 4, "gap_pts": 4})
    (ENGINE_ROOT / "validation").mkdir(exist_ok=True)
    out.to_csv(ENGINE_ROOT / "validation" / "plans_cpi_check.csv", index=False, lineterminator="\n")
    print(out.to_string(index=False))

    # ---------------- PV-17: long-range plan fixed costs per trading store-day
    params = Params(cfg.calibrated_parameters, cfg.calibrated_vectors)
    months = P.fiscal_months(build_dim_date(cfg.first_fiscal_year, cfg.last_fiscal_year))
    mi = months.set_index("key")
    as_of = P._d(dim.loc["LRP_2025"].as_of_date)
    st = pd.read_csv(cfg.structure_dir / "stores_master.csv")
    opens = [P._d(o) for o in st.open_date if P.commitment_date(months, P._d(o)) <= as_of]
    sch = pd.read_csv(cfg.structure_dir / "lrp_2025_openings.csv")
    opens += [mi.loc[r.fiscal_year * 100 + r.fiscal_month].start + timedelta(days=13) for r in sch.itertuples()]
    base_open = [P._d(o) for o in st.open_date]

    def store_days(open_dates, fy):
        ks = months[months.fiscal_year == fy]
        a, b = ks.start.min(), ks.end.max()
        return sum(max(0, (b - max(a, o)).days + 1) for o in open_dates if o <= b)

    base26 = store_days(base_open, 2026)
    rec = [{"item": "FY2026 base-world trading store-days", "fiscal_year": 2026, "value": base26},
           {"item": "CO-12b x base-world store-days less CO-12a (CAD)", "fiscal_year": 2026,
            "value": round(params.value("CO-12b") * base26 - params.value("CO-12a"), 4)},
           {"item": "CO-10c x base-world store-days less CO-10a (CAD)", "fiscal_year": 2026,
            "value": round(params.value("CO-10c") * base26 - params.value("CO-10a"), 4)}]
    for fy in P.PLAN_YEARS["LRP_2025"]:
        sd = store_days(opens, fy)
        days = int(months[months.fiscal_year == fy].days.sum())
        rec += [{"item": "LRP planned trading store-days", "fiscal_year": fy, "value": sd},
                {"item": "LRP average trading stores", "fiscal_year": fy, "value": round(sd / days, 2)},
                {"item": "LRP head office at Jan 2025 prices (CAD)", "fiscal_year": fy, "value": round(params.value("CO-12b") * sd, 2)},
                {"item": "LRP fixed distribution at Jan 2025 prices (CAD)", "fiscal_year": fy, "value": round(params.value("CO-10c") * sd, 2)}]
    lrp = pd.DataFrame(rec)
    lrp.to_csv(ENGINE_ROOT / "validation" / "plans_lrp_fixed_cost_check.csv", index=False, lineterminator="\n")
    print()
    print(lrp.to_string(index=False))
