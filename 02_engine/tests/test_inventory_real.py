"""Milestone 5 validation on the real sealed world. Runs only where the private files exist."""
import numpy as np
import pandas as pd
import pytest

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
    rows = (s["gross"].astype(np.int64) - s["discount"] - s["markdown"] - s["returns"]).sum(axis=1) / 100
    ns = np.zeros(len(i["context"].days))
    np.add.at(ns, pd.Index(i["context"].days).get_indexer(f.date.to_numpy()), rows)
    return i, ns


def test_real_ledger_ties_and_never_goes_negative(real):
    L = real[0]["ledger"]
    assert (L["on_hand"] >= 0).all()
    for m in L["months"]:
        assert np.array_equal(m["open_v"] + m["rec_v"] - m["cogs_v"] - m["shrink_v"] - m["wo_v"] - m["round_v"],
                              m["close_v"])
        assert np.array_equal(m["close_u"], m["on_hand"] + m["in_transit_u"])


def test_real_emergency_receipts(real):
    i = real[0]
    e = INV.emergency_summary(i["context"], i["ledger"], 202601)
    assert e["emergency_share_pct"] < 2, "IN-14"
    assert e["item_month_share_pct"] < 1, "IN-15"


def test_real_fy2026_bands_reported(real):
    """Probabilistic bands: reported against their ranges, never asserted or retuned (run with -s to see)."""
    i, ns = real
    m = INV.fy_metrics(i["context"], i["ledger"], ns)
    warm = INV.emergency_summary(i["context"], i["ledger"], 202504)
    for name, k, lo, hi in [("WC-08 turns", "turns", 3.8, 4.8), ("WC-07 holiday build", "holiday_build", 1.07, 1.31),
                            ("MP-08 shrink % of sales", "shrink_pct_sales", 1.3, 1.7),
                            ("SE-08 gross margin %", "gross_margin_pct", 40, 42),
                            ("MP-13 imported share % (reported only)", "imported_share_pct", 45, 52)]:
        print(f"{name}: {m[k]:.3f} ({'inside' if lo <= m[k] <= hi else 'outside'} {lo} to {hi})")
    print(f"FY2025 warm-up diagnostic, emergency receipts from FY2025 Q2: {warm['emergency_share_pct']:.2f}% of receipts")
