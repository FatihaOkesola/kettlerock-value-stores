"""Milestone 7 on the real sealed world. Runs only where the private files exist.

The firewall test is asserted for every version; plan-against-actual results and covenant outlooks are printed,
never asserted or tuned (run with -s to see them)."""
import dataclasses
import tempfile
from pathlib import Path

import pandas as pd
import pytest

from kettlerock_engine import plans as P
from kettlerock_engine.seal import SEALED_FILE


@pytest.fixture(scope="module")
def real(cfg, params, tables):
    if not (cfg.sealed_dir / SEALED_FILE).exists():
        pytest.skip("No sealed file on this machine")
    from kettlerock_engine.build import build_history
    hist = build_history(cfg, params, tables)
    return {**tables, **hist}


def test_real_firewall(real, cfg, params):
    act = {k: (v[v.scenario_id == "ACT"].reset_index(drop=True) if "scenario_id" in v.columns and k.startswith("fact_") else v)
           for k, v in real.items()}
    results = P.generate_plans(cfg, params, act)
    for sid in P.GENERATED:
        snap = P.make_snapshot(sid, act, cfg)
        bg = results[P.BUDGET_OF[sid]]["growth"] if sid in P.BUDGET_OF else None
        tmp = Path(tempfile.mkdtemp()) / "sources"
        P.perturb_macro_sources(cfg.calibration_sources, snap.as_of, tmp)
        cfg2 = dataclasses.replace(cfg, calibration_sources=tmp)
        again = P.build_version(P.make_snapshot(sid, P.perturb_after_cutoffs(act, snap), cfg2), params, cfg.structure_dir, bg)
        before, after = P.version_outputs(results[sid], cfg, params), P.version_outputs(again, cfg2, params)
        for name in before:
            pd.testing.assert_frame_equal(before[name].reset_index(drop=True), after[name].reset_index(drop=True), obj=f"{sid} {name}")


def test_real_results_reported(real, tables):
    pva = P.plan_vs_actual(real["fact_pnl_month"], tables["dim_account"])
    for r in pva.itertuples():
        print(f"{r.scenario_id:<15} {r.months}  {r.measure:<16} plan {r.plan:>14,.0f}  actual {r.actual:>14,.0f}  "
              f"variance {r.variance:>12,.0f} ({r.variance_pct:+.1f}%)")
    a = real["ref_assumptions"]
    for sid in P.GENERATED:
        g = a[(a.assumption_set_id == f"AS_{sid}") & a.assumption_id.isin(["PV-02a", "PV-02b"])]
        print(sid, "; ".join(f"{x.name} {float(x.value):.2f}% ({x.origin})" for x in g.itertuples()))
    cd = real["fact_cash_debt_month"]
    t = cd[(cd.row_type == "plan") & (cd.covenant_test_month == 1)]
    for r in t.itertuples():
        print(f"{r.scenario_id:<15} {r.fiscal_year}-{r.fiscal_month:02d} leverage {r.leverage or 'n/m'} against {r.covenant_max}: {r.covenant_status}")
