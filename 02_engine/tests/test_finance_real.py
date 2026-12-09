"""Milestone 6 validation on the real sealed world. Runs only where the private files exist.

Hard checks are asserted; probabilistic bands, covenant results and liquidity are printed, never asserted
or retuned (run with -s to see them)."""
import pytest

from kettlerock_engine import finance as F
from kettlerock_engine import inventory as INV
from kettlerock_engine import sales as SA
from kettlerock_engine.traffic import build_traffic, read_sealed
from kettlerock_engine.seal import SEED_FILE, SEALED_FILE, verify_seal
from kettlerock_engine.world import seed_from_hex


@pytest.fixture(scope="module")
def real(cfg, params, tables):
    if not (cfg.sealed_dir / SEALED_FILE).exists():
        pytest.skip("No sealed file on this machine")
    verify_seal(cfg)
    seed = (cfg.sealed_dir / SEED_FILE).read_text(encoding="ascii").strip()
    sb = (cfg.sealed_dir / SEALED_FILE).read_bytes()
    f = build_traffic(cfg, params, tables, seed, sb, keep_components=True)
    s = SA.generate_sales(cfg, params, tables, f, seed, sb)
    i = INV.generate_inventory(cfg, params, tables, f, s, seed_from_hex(seed), read_sealed(sb).events)
    return F.generate_finance(cfg, params, tables, f, s, i)       # raises if the balance sheet fails to balance


def test_real_cash_flow_and_rolls(real):
    M = real["months"]
    indirect = (M.net_income + M.depreciation - (M.inventory - M.open_inventory + M.cost_rounding)
                - (M.deposits - M.open_deposits) + (M.supplier_payables - M.open_supplier_payables)
                + (M.freight_payables - M.open_freight_payables))
    assert (indirect == M.operating_cash_flow).all()
    flows = M.operating_cash_flow - M.capex_paid - M.term_loan_repaid + M.revolver_drawn - M.revolver_repaid - M.distributions
    assert (M.open_cash + flows == M.cash).all()
    assert (M.open_equity + M.net_income - M.distributions - M.cost_rounding == M.equity).all()


def test_real_cash_floor_or_full_draw(real, params):
    M = real["months"]
    assert ((M.cash >= F.to_v(params.value("CAP-08"))) | (M.revolver == F.to_v(params.value("CAP-03")))).all()
    assert M.term_loan.iloc[-1] == F.to_v(32_000_000)


def test_real_results_reported(real):
    M = real["months"].assign(fy=lambda d: d.key // 100)
    y = M.groupby("fy")[["net_sales", "store_labour", "occupancy", "other_store_costs", "cost_of_goods",
                         "adjusted_ebitda"]].sum()
    for fy in (2025, 2026):
        r = y.loc[fy]
        pct = lambda c: 100 * r[c] / r.net_sales
        contrib = 100 - pct("cost_of_goods") - pct("store_labour") - pct("occupancy") - pct("other_store_costs")
        print(f"FY{fy}: labour {pct('store_labour'):.2f}%, occupancy {pct('occupancy'):.2f}%, "
              f"store contribution {contrib:.2f}%, adjusted EBITDA {pct('adjusted_ebitda'):.2f}%")
    for _, r in M[M.covenant_test_month == 1].iterrows():
        lev = "n/m" if r.leverage is None else f"{r.leverage:.2f}x"
        print(f"Covenant {r.key}: leverage {lev} against {r.covenant_max:.2f}x: {r.covenant_status}")
    print(f"Opening modelled book equity: ${real['opening']['equity'] / F.SCALE:,.0f}")
    print(f"Highest revolver: ${M.revolver.max() / F.SCALE:,.0f}; months below minimum liquidity: "
          f"{int(M.liquidity_shortfall.sum())}; months below the cash floor: {int(M.cash_floor_shortfall.sum())}")
