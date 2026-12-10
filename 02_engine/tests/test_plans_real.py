"""Milestone 7 on the real sealed world. Runs only where the private files exist.

The firewall test is asserted for every version; plan-against-actual results and covenant outlooks are printed,
never asserted or tuned (run with -s to see them)."""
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
    diffs = P.firewall_differences(act, P.generate_plans(cfg, params, act), cfg, params)
    assert all(d is None for d in diffs.values()), diffs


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
