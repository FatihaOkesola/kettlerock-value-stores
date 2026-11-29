"""Milestone 4 validation on the real sealed world. Runs only where the private files exist."""
import numpy as np
import pytest

from kettlerock_engine import sales as SA
from kettlerock_engine.traffic import build_traffic, read_sealed
from kettlerock_engine.seal import SEED_FILE, SEALED_FILE, verify_seal


@pytest.fixture(scope="module")
def real(cfg, params, tables):
    if not (cfg.sealed_dir / SEALED_FILE).exists():
        pytest.skip("No sealed file on this machine")
    verify_seal(cfg)
    seed = (cfg.sealed_dir / SEED_FILE).read_text(encoding="ascii").strip()
    sb = (cfg.sealed_dir / SEALED_FILE).read_bytes()
    f = build_traffic(cfg, params, tables, seed, sb, keep_components=True)
    s = SA.generate_sales(cfg, params, tables, f, seed, sb)
    return f, s, SA.publish(f, s, tables), read_sealed(sb)


def test_real_reconciliations(real):
    f, s, out, _ = real
    cat, tr, iw = out["fact_sales_category_day"], out["fact_traffic_day"], out["fact_sales_item_week"]
    assert cat.units_sold.sum() == tr["items"].sum() == iw.units_sold.sum()
    assert np.isclose(cat.net_sales.sum(), iw.net_sales.sum(), atol=1e-6)
    assert np.allclose(cat.gross_sales - cat.discounts - cat.markdowns - cat.returns_value, cat.net_sales, atol=1e-9)


def test_real_calibration_targets(real, params):
    r = real[1]["calibration"].report
    for c, pid in zip(SA.CATS, ["MP-02", "MP-03", "MP-04"]):
        assert r["net_sales_share"][c] == pytest.approx(params.value(pid) / 100, abs=1e-4)
    assert r["markdown_rate"] == pytest.approx(params.value("MP-09") / 100, abs=1e-4)


def test_real_category_noise(real):
    f, s, _, sealed = real
    n = SA.category_noise(f, s, sealed.events)
    assert 0.065 <= n.noise_sd.median() <= 0.085, "category weekly noise outside VAR-02"
    assert 0.10 <= n.lag1_autocorr.median() <= 0.26, "category weekly persistence outside VAR-03"
