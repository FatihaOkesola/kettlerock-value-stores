"""Milestone 4: items, category sales and item sales. Built from public test seeds, never the private one."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from kettlerock_engine import sales as SA
from kettlerock_engine.traffic import growth_index, read_sealed


@pytest.fixture(scope="module")
def s(sales_components):
    return sales_components


@pytest.fixture(scope="module")
def cat(history, tables):
    return history["fact_sales_category_day"].merge(tables["dim_date"][["date_id", "fiscal_year", "fiscal_week"]], on="date_id")


@pytest.fixture(scope="module")
def iw(history):
    return history["fact_sales_item_week"]


@pytest.fixture(scope="module")
def tr(history, tables):
    return history["fact_traffic_day"].merge(tables["dim_date"][["date_id", "fiscal_year"]], on="date_id")


# ---------------------------------------------------------------- exact reconciliations (section 20)

def test_items_equal_category_units_sold(tr, cat):
    by_day = cat.groupby(["store_id", "date_id"]).units_sold.sum()
    t = tr.set_index(["store_id", "date_id"])["items"]
    assert (by_day.reindex(t.index) == t).all()


def test_gross_to_net_identity(cat, iw):
    for d in (cat, iw):
        assert np.allclose(d.gross_sales - d.discounts - d.markdowns - d.returns_value, d.net_sales, atol=1e-9)
        assert (d.net_units == d.units_sold - d.units_returned).all()
        assert (d.units_returned <= d.units_sold).all() and (d.units_returned >= 0).all()


def test_item_weeks_sum_to_category_weeks(cat, iw, tables):
    p = tables["dim_product"][["product_id", "category"]]
    a = iw.merge(p, on="product_id").groupby(["store_id", "fiscal_year", "fiscal_week", "category"])
    b = cat.groupby(["store_id", "fiscal_year", "fiscal_week", "category"])
    cols = ["units_sold", "units_returned", "net_units", "gross_sales", "discounts", "markdowns", "returns_value", "net_sales"]
    x, y = a[cols].sum(), b[cols].sum()
    y = y[(y != 0).any(axis=1)]
    x = x.reindex(y.index).fillna(0)
    assert np.allclose(x.to_numpy(), y.to_numpy(), atol=1e-6)


def test_money_is_whole_cents(cat, iw):
    for d in (cat, iw):
        for c in ["gross_sales", "discounts", "markdowns", "returns_value", "net_sales"]:
            assert np.allclose(d[c] * 100, np.round(d[c] * 100), atol=1e-6)


def test_closed_days_sell_nothing(tr):
    closed = tr[~tr.trading_status.isin(["open", "reduced_hours"])]
    assert (closed["items"] == 0).all()


def test_average_selling_price_definition(iw):
    pos = iw[iw.net_units > 0]
    assert np.allclose(pos.average_selling_price, (pos.net_sales / pos.net_units).round(4))
    assert iw[iw.net_units == 0].average_selling_price.isna().all()


# ---------------------------------------------------------------- calibration and rates

def test_base_calibration_hits_its_targets(s, params):
    r = s["calibration"].report
    for c, pid in zip(SA.CATS, ["MP-02", "MP-03", "MP-04"]):
        assert r["net_sales_share"][c] == pytest.approx(params.value(pid) / 100, abs=1e-4)
    assert r["markdown_rate"] == pytest.approx(params.value("MP-09") / 100, abs=1e-4)
    counts = {"Christmas": 14, "Halloween": 10, "Easter and spring": 6, "Summer": 6, "Back-to-school": 6}
    for w, n in counts.items():
        assert r["window_share_of_seasonal_units"][w] == pytest.approx(n / 42, abs=1e-3)
    assert s["calibration"].units_per_transaction * r["net_sales_per_unit"] == pytest.approx(params.value("SE-06"), rel=1e-9)


def test_realised_fy2026_mix_and_rates(cat, params):
    y = cat[cat.fiscal_year == 2026]
    g = y.groupby("category")[["gross_sales", "discounts", "markdowns", "returns_value", "net_sales"]].sum()
    share = g.net_sales / g.net_sales.sum()
    for c, pid in zip(SA.CATS, ["MP-02", "MP-03", "MP-04"]):
        assert abs(share[c] - params.value(pid) / 100) <= 0.02
    t = g.sum()
    assert 0.004 <= t.discounts / t.gross_sales <= 0.006
    assert 0.012 <= t.markdowns / t.gross_sales <= 0.018
    assert 0.0085 <= t.returns_value / t.gross_sales <= 0.0115


def test_realised_fy2026_ticket(cat, tr, params):
    net = cat[cat.fiscal_year == 2026].net_sales.sum()
    trx = tr[tr.fiscal_year == 2026].transactions.sum()
    assert abs(net / trx / params.value("SE-06") - 1) <= 0.05


def test_markdowns_only_on_seasonal_clearance(cat, s):
    assert (cat[cat.category != "Seasonal"].markdowns == 0).all()
    clear_days = set()
    for w in s["windows"]:
        d = w.clr_start
        while d <= w.clr_end:
            clear_days.add(d); d = date.fromordinal(d.toordinal() + 1)
    md = cat[(cat.category == "Seasonal") & (cat.markdowns > 0)]
    assert set(pd.to_datetime(md.date).dt.date) <= clear_days


def test_clearance_price_rounds_half_up(params, tables):
    it = SA.item_table(params, tables["dim_product"], 1)
    assert dict(zip(it.price_cents, it.clearance_cents))[125] == 63
    assert dict(zip(it.price_cents, it.clearance_cents))[150] == 75


# ---------------------------------------------------------------- seasonality is applied once

def test_category_shares_never_multiply_total_demand(s, traffic_components, tables, test_sealed_bytes):
    """Expected units per transaction follow U x the ticket growth index on every trading day."""
    f = traffic_components
    sealed = read_sealed(test_sealed_bytes)
    g = f.date.map(growth_index(tables["dim_date"], sealed.comp_tkt)).to_numpy()
    E = s["expected_by_bucket"].sum(axis=1).to_numpy()
    on = f.transactions.to_numpy() > 0
    assert np.allclose(E[on] / f.transactions.to_numpy()[on], s["calibration"].units_per_transaction * g[on], rtol=1e-9)


def test_seasonal_items_sell_only_in_window_or_clearance(s, traffic_components):
    it, f = s["items_table"], traffic_components
    dates = f.date.to_numpy()
    for w in SA.WINDOW_NAMES:
        cols = (it.group == w).to_numpy()
        allowed = np.zeros(len(f), dtype=bool)
        for x in s["windows"]:
            if x.name == w:
                allowed |= ((dates >= x.start) & (dates <= x.end)) | ((dates >= x.clr_start) & (dates <= x.clr_end))
        assert s["units_sold"][~allowed][:, cols].sum() == 0


def test_seasonal_profile_rises_to_the_final_fourteen_days():
    w = SA.seasonal_windows([2025])
    xmas = next(x for x in w if x.name == "Christmas")
    days = [date(2025, 11, 1), date(2025, 12, 10), date(2025, 12, 11), date(2025, 12, 24)]
    assert list(xmas.profile(np.array(days))) == pytest.approx([1.0, 3.0 - 2 / 40, 3.0, 3.0])


# ---------------------------------------------------------------- items

def _top20(units: pd.Series) -> float:
    u = units.sort_values(ascending=False)
    k = int(round(0.2 * len(u)))
    return u.iloc[:k].sum() / u.sum()


def test_item_concentration_var04(iw, tables, params):
    p = tables["dim_product"][["product_id", "category"]]
    y = iw[iw.fiscal_year == 2026].merge(p, on="product_id")
    lo, hi = params.bounds("VAR-04")
    for c in ["Consumables", "General merchandise"]:
        assert lo <= _top20(y[y.category == c].groupby("product_id").units_sold.sum()) <= hi


def test_zero_sales_weeks_var05(iw, tables):
    p = tables["dim_product"][["product_id", "category"]]
    d = iw.merge(p, on="product_id")
    d = d[d.category != "Seasonal"].sort_values(["store_id", "product_id", "fiscal_year", "fiscal_week"])
    first = d.units_sold.gt(0).groupby([d.store_id, d.product_id]).cummax()
    assert (d[first].units_sold == 0).mean() <= 0.20


def test_popularity_is_evenly_spaced_and_seed_assigned(params, tables):
    a, b = SA.item_table(params, tables["dim_product"], 1), SA.item_table(params, tables["dim_product"], 2)
    for g in a.group.unique():
        assert np.allclose(np.sort(a[a.group == g].popularity), np.sort(b[b.group == g].popularity))
    assert not np.allclose(a.popularity, b.popularity)


# ---------------------------------------------------------------- category noise (TR-12)

def test_category_noise_in_bands(s, traffic_components, test_sealed_bytes, params):
    n = SA.category_noise(traffic_components, s, read_sealed(test_sealed_bytes).events)
    assert len(n) >= 30
    lo, hi = params.bounds("VAR-02")
    lo, hi = 0.065, 0.085                      # VAR-02 validation band
    assert lo <= n.noise_sd.median() <= hi
    lo, hi = 0.10, 0.26                        # VAR-03 validation band
    assert lo <= n.lag1_autocorr.median() <= hi


# ---------------------------------------------------------------- seasonal sell-through miss (MP-09d)

def test_seasonal_miss_records_are_kept_for_milestone_5(miss_world):
    f, s, sb = miss_world
    rec = s["seasonal_internal"]
    ev = read_sealed(sb).events
    e = ev[ev.type == "seasonal_sell_through_miss"].iloc[0]
    sf = float(e.unit_shortfall_pct) / 100
    assert len(rec) > 0 and set(rec.columns) >= {"full_price_demand_before_miss", "lost_full_price_units",
                                                  "diverted_to_clearance", "unsold_units"}
    assert np.allclose(rec.lost_full_price_units, rec.full_price_demand_before_miss * sf)
    assert np.allclose(rec.diverted_to_clearance, 0.5 * rec.lost_full_price_units)
    assert np.allclose(rec.unsold_units, rec.lost_full_price_units - rec.diverted_to_clearance)


def test_seasonal_miss_lowers_full_price_and_raises_clearance(miss_world):
    f, s, sb = miss_world
    ev = read_sealed(sb).events
    e = ev[ev.type == "seasonal_sell_through_miss"].iloc[0]
    w = next(x for x in s["windows"] if x.name == SA.WORLD_WINDOW_NAMES.get(e.window, e.window)
             and str(x.start) == e.window_start)
    E = s["expected_by_bucket"]
    rec = s["seasonal_internal"]
    assert E[f"{w.key}|full"].sum() == pytest.approx(rec.full_price_demand_before_miss.sum() - rec.lost_full_price_units.sum())
    other = next(x for x in s["windows"] if x.name == w.name and x.year == w.year + 1)
    ratio_miss = E[f"{w.key}|clear"].sum() / (E[f"{w.key}|full"].sum() + rec.lost_full_price_units.sum())
    ratio_normal = E[f"{other.key}|clear"].sum() / E[f"{other.key}|full"].sum() if f"{other.key}|clear" in E else None
    if ratio_normal:
        assert ratio_miss > ratio_normal


# ---------------------------------------------------------------- reproducibility and rules

def test_same_seed_same_sales(cfg, params, tables, test_sealed_bytes, history):
    from conftest import TEST_SEED
    from kettlerock_engine.build import build_history_from
    again = build_history_from(cfg, params, tables, TEST_SEED, test_sealed_bytes)
    for k in history:
        assert again[k].to_csv(index=False) == history[k].to_csv(index=False), k


def test_code_constants_match_parameter_text(params):
    assert "final 14 calendar days" in params.row("DS-13")["central_value"]
    assert "from 1 on the window's first calendar day to 3" in params.row("DS-13")["central_value"]
    assert params.value("MP-09a") / 100 == SA.CLEARANCE_DEPTH
    assert params.value("MP-09d") == SA.DIVERTED_SHARE
    assert "November 1 to 7" in params.row("DS-14")["central_value"]
    assert "December 26 to January 15" in params.row("DS-14")["central_value"]
    assert "7 calendar days after each window ends" in params.row("DS-14")["central_value"]
