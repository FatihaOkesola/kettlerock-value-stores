"""Milestone 5: cost of goods and inventory. Built from public test seeds, never the private one."""
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from kettlerock_engine import inventory as INV
from kettlerock_engine.sales import CATS


@pytest.fixture(scope="module")
def inv(inventory_components):
    return inventory_components


@pytest.fixture(scope="module")
def ctx(inv):
    return inv["context"]


@pytest.fixture(scope="module")
def L(inv):
    return inv["ledger"]


@pytest.fixture(scope="module")
def net_sales_day(ctx, traffic_components, sales_components):
    s = sales_components
    rows = (s["gross"].astype(np.int64) - s["discount"] - s["markdown"] - s["returns"]).sum(axis=1) / 100
    out = np.zeros(len(ctx.days))
    np.add.at(out, pd.Index(ctx.days).get_indexer(traffic_components.date.to_numpy()), rows)
    return out


def _to_units(col: pd.Series) -> np.ndarray:
    """Published 4-decimal strings to whole multiples of $0.0001."""
    return np.array([int(Decimal(x) * INV.SCALE) for x in col], dtype=np.int64)


# ---------------------------------------------------------------- the ledger ties exactly

def test_roll_forward_ties_every_item_and_month(L):
    for m in L["months"]:
        assert np.array_equal(m["open_v"] + m["rec_v"] - m["cogs_v"] - m["shrink_v"] - m["wo_v"] - m["round_v"],
                              m["close_v"])
        assert np.array_equal(m["open_u"] + m["rec_u"] - m["net_u"] - m["shrink_u"] - m["wo_u"], m["close_u"])


def test_cost_rounding_only_where_an_item_is_depleted_and_immaterial(L):
    """IN-10: the adjustment is booked only when an item's closing units are zero; it is not a cost."""
    total = 0
    for m in L["months"]:
        assert (m["close_u"][m["round_v"] != 0] == 0).all()
        assert (m["close_v"][m["close_u"] == 0] == 0).all()
        total += np.abs(m["round_v"]).sum()
    lcus = sum(m["cogs_v"].sum() for m in L["months"])
    assert total / lcus < 1e-5


def test_closing_units_are_stock_on_hand_plus_in_transit(L):
    for a, b in zip(L["months"][:-1], L["months"][1:]):
        assert np.array_equal(a["close_u"], b["open_u"]) and np.array_equal(a["close_v"], b["open_v"])
    for m in L["months"]:
        assert np.array_equal(m["close_u"], m["on_hand"] + m["in_transit_u"])


def test_stock_on_hand_is_never_negative(L):
    assert (L["on_hand"] >= 0).all()
    assert (L["in_transit"] >= 0).all()


def test_published_roll_forward_and_cost_of_goods(history):
    d = history["fact_inventory_month"]
    v = {c: _to_units(d[c]) for c in d.columns[5:]}
    assert np.array_equal(v["opening_inventory"] + v["receipts"] - v["landed_cost_of_units_sold"] - v["shrink"]
                          - v["write_downs"] - v["cost_rounding"], v["closing_inventory"])
    assert np.array_equal(v["landed_cost_of_units_sold"] + v["shrink"] + v["write_downs"] - v["supplier_rebates"],
                          v["cost_of_goods"])
    assert (v["emergency_receipts"] <= v["receipts"]).all() and (v["in_transit"] <= v["closing_inventory"]).all()


def test_rebates_are_one_percent_of_pre_rebate_cost_of_goods(history, params):
    d = history["fact_inventory_month"]
    pre = _to_units(d.landed_cost_of_units_sold) + _to_units(d.shrink) + _to_units(d.write_downs)
    assert np.array_equal(_to_units(d.supplier_rebates), np.floor(pre * params.value("MP-12") / 100 + 0.5).astype(np.int64))


def test_landed_cost_ties_across_the_three_tables(history):
    cat = _to_units(history["fact_sales_category_day"].landed_cost_of_units_sold).sum()
    iw = _to_units(history["fact_sales_item_week"].landed_cost_of_units_sold).sum()
    im = _to_units(history["fact_inventory_month"].landed_cost_of_units_sold).sum()
    assert cat == iw == im


def test_product_margin_is_net_sales_less_landed_cost(history):
    c = history["fact_sales_category_day"]
    ns = np.array([int(Decimal(str(x)) * INV.SCALE) for x in c.net_sales.round(2)], dtype=np.int64)
    assert np.array_equal(ns - _to_units(c.landed_cost_of_units_sold), _to_units(c.product_margin))


def test_returns_reverse_at_their_original_cost(ctx, L, traffic_components, sales_components):
    """A return is booked on the day of sale, so it reverses at the same month's average cost as the sale."""
    lc = INV.landed_cost_rows(ctx, L, traffic_components, sales_components)
    keys, W = INV._month_frame(ctx, L)
    month = dict(zip(ctx.days, ctx.month_of_day))
    w = W[pd.Index(keys).get_indexer(traffic_components.date.map(month).to_numpy())]
    s = sales_components
    assert np.array_equal(lc, s["units_sold"].astype(np.int64) * w - s["units_returned"].astype(np.int64) * w)


def test_average_cost_is_the_periodic_weighted_average(L):
    for m in L["months"]:
        den = m["open_u"] + m["rec_u"]
        ok = den > 0
        expect = np.floor((m["open_v"] + m["rec_v"])[ok] / den[ok] + 0.5)
        assert np.array_equal(m["wac"][ok], expect.astype(np.int64))


# ---------------------------------------------------------------- the day and emergency receipts

def test_emergency_receipt_covers_exactly_the_shortfall(L, inv):
    """On a day with an emergency receipt, stock after sales is zero, so the day ends holding only that
    day's returns (unless the day also books shrink or a write-off)."""
    em = L["emergency_units"] > 0
    quiet = (L["shrink_units"] == 0) & (L["write_off_units"] == 0)
    assert em.any()
    assert np.array_equal(L["on_hand"][em & quiet], inv["returned"][em & quiet])


def test_emergency_receipts_rare_once_forecasts_have_history(ctx, L):
    """Hard gate, steady state from FY2026 (IN-14, IN-15). FY2025 is the warm-up period: its start-up
    diagnostic from FY2025 Q2 is reported, not tested."""
    e = INV.emergency_summary(ctx, L, 202601)
    assert e["emergency_share_pct"] < 2, "IN-14"
    assert e["item_month_share_pct"] < 1, "IN-15"
    warm = INV.emergency_summary(ctx, L, 202504)
    assert warm["emergency_share_pct"] > e["emergency_share_pct"]


def test_shrink_is_capped_and_near_its_unit_rate(L, ctx):
    """Non-seasonal items carry stock at every month end, so their shrink follows the unit rate; seasonal
    items hold none after their write-off, where the cap at the pre-shrink closing stock binds."""
    M = [m for m in L["months"] if m["key"] // 100 == 2026]
    reg = (ctx.items.category != "Seasonal").to_numpy()
    rate = sum(m["shrink_u"][reg].sum() for m in M) / sum(np.maximum(m["net_u"], 0)[reg].sum() for m in M)
    assert rate == pytest.approx(ctx.shrink_rate, rel=0.02)
    for m in L["months"]:
        assert (m["on_hand"] >= 0).all()          # after shrink: the cap held


def test_seasonal_stock_is_written_off_at_clearance_end(ctx, L):
    seen = 0
    for w in ctx.windows:
        if ctx.days[0] <= w.clr_end <= ctx.days[-1]:
            t = ctx.days.index(w.clr_end)
            m = (ctx.items.group == w.name).to_numpy()
            assert (L["on_hand"][t, m] == 0).all(), w.key
            seen += 1
    assert seen >= 10


# ---------------------------------------------------------------- orders use only what is known

def test_order_timelines(ctx, L):
    po = L["orders"]
    imp = po[po.kind == "import"]
    assert ((imp.arrival_date - imp.order_date).map(lambda x: x.days) == 7 * INV.IMPORT_ORDER_WEEKS).all()
    assert ((imp.arrival_date - imp.ship_date).map(lambda x: x.days) == 7 * INV.WC05_WEEKS).all()
    dom = po[po.kind == "domestic"]
    assert (dom.ship_date == dom.arrival_date).all()
    assert all(d.weekday() == 6 for d in dom.arrival_date)
    windows = {w.key: w for w in ctx.windows}
    for _, r in po[po.kind == "seasonal"].drop_duplicates("window").iterrows():
        w = windows[r.window]
        lead = INV.SEASONAL_ARRIVAL_WEEKS if w.name in INV.HOLIDAY_WINDOWS else ctx.other_arrival_weeks
        assert r.arrival_date == w.start - timedelta(weeks=lead)
        assert r.order_date == r.arrival_date - timedelta(weeks=INV.IMPORT_ORDER_WEEKS)
        assert r.ship_date == r.arrival_date - timedelta(weeks=INV.WC05_WEEKS)


def test_forecast_reads_only_sales_before_the_order_date(ctx, inv):
    net = inv["sold"] - inv["returned"]
    tau = date(2025, 6, 1)
    cut = ctx.days.index(tau)
    later = net.copy()
    later[cut:] = later[cut:] * 3 + 7                  # change everything from the order date on
    a, b = INV.Forecaster(ctx, net), INV.Forecaster(ctx, later)
    for start, end in [(tau, date(2025, 6, 28)), (date(2025, 8, 31), date(2025, 10, 4))]:
        assert np.array_equal(a.regular(tau, start, end)[0], b.regular(tau, start, end)[0])
    w = next(x for x in ctx.windows if x.key == "Christmas|2025")
    assert np.array_equal(a.seasonal(tau, w)[0], b.seasonal(tau, w)[0])


def test_orders_before_a_date_ignore_later_sales(ctx, inv, L):
    """Re-running the ledger with different sales after a date leaves every earlier order unchanged."""
    tau = date(2025, 6, 1)
    cut = ctx.days.index(tau)
    sold, ret = inv["sold"].copy(), inv["returned"].copy()
    sold[cut:] = sold[cut:] * 2
    from conftest import TEST_SEED
    from kettlerock_engine.world import seed_from_hex
    L2 = INV.run_ledger(ctx, sold, ret, seed=seed_from_hex(TEST_SEED))
    a = L["orders"][L["orders"].order_date < tau].reset_index(drop=True)
    b = L2["orders"][L2["orders"].order_date < tau].reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)


def test_start_up_uses_the_public_plan_then_history(L):
    po = L["orders"]
    reg = po[po.kind.isin(["domestic", "import"])]
    assert (reg[reg.order_date < date(2024, 5, 5)].method == "F4").all()
    assert (reg[reg.order_date >= date(2024, 5, 5)].method == "F1").all()
    sea = po[po.kind == "seasonal"]
    assert (sea[sea.window.str.endswith("2024")].method == "F4").all()
    assert (sea[~sea.window.str.endswith("2024")].method == "F3").all()


def test_start_up_item_shares_are_prior_management_knowledge(ctx, inv):
    """IN-04: before history exists, item shares are the catalogue popularity fixed when the world is drawn;
    they do not move when FY2025-FY2027 sales change."""
    assert np.array_equal(ctx.start_share, ctx.items.popularity.to_numpy(dtype=float))
    net = inv["sold"] - inv["returned"]
    a, b = INV.Forecaster(ctx, net), INV.Forecaster(ctx, net * 5 + 3)
    tau = date(2024, 3, 3)
    fa, ma = a.regular(tau, tau, date(2024, 4, 6))
    fb, _ = b.regular(tau, tau, date(2024, 4, 6))
    assert ma == "F4" and np.array_equal(fa, fb)
    cons = (ctx.items.category == "Consumables").to_numpy()
    assert np.allclose(fa[cons] / fa[cons].sum(), ctx.start_share[cons] / ctx.start_share[cons].sum())


def test_store_stock_is_the_new_store_opening_inventory(ctx, params):
    assert (ctx.store_stock * ctx.base_landed / INV.SCALE).sum() == pytest.approx(params.value("SE-15"))
    assert (ctx.store_stock[(ctx.items.category == "Seasonal").to_numpy()] == 0).all()


def test_store_opening_receipts_are_one_time_and_never_double_counted(ctx, L, inv, tables):
    """Each store's stock enters the cover target once, in the month before it opens; stores trading at
    the start are in the opening stock and have no opening receipt."""
    rec = inv["store_openings"]
    first_end = ctx.months.set_index("key").loc[ctx.month_of_day[0], "end"]
    opened = pd.to_datetime(tables["dim_store"].open_date).dt.date
    in_opening_stock = set(tables["dim_store"].store_id[opened <= first_end])
    assert not in_opening_stock & set(rec.store_id)
    assert rec.store_id.is_unique and len(rec) >= 10
    assert np.allclose(rec.units, ctx.store_stock.sum())
    for _, r in rec.iterrows():
        k_open = ctx.months[(ctx.months.start <= r.open_date) & (ctx.months.end >= r.open_date)].key.iloc[0]
        keys = list(ctx.months.key)
        assert keys[keys.index(k_open) - 1] == r.receipt_fiscal_year * 100 + r.receipt_fiscal_month
    # the target's store count is a level: it rises by exactly one store per opening, never again
    ends = ctx.months.end.tolist()
    counts = [int((ctx.store_open <= e).sum()) for e in ends]
    assert all(b - a == int(((ctx.store_open > ea) & (ctx.store_open <= eb)).sum())
               for a, b, ea, eb in zip(counts, counts[1:], ends, ends[1:]))


def test_opening_position_is_valued_at_the_opening_cost_row(ctx, L):
    assert np.array_equal(L["opening_value"], L["opening_units"] * ctx.base_landed)
    assert np.array_equal(L["months"][0]["open_v"], L["opening_value"])


# ---------------------------------------------------------------- costs, FX and cost history

def test_cost_history_labels_are_neutral(history):
    ch = history["fact_cost_history"]
    allowed = set(INV.CHANGE_REASONS)
    for r in ch.change_reason.unique():
        assert set(r.split("; ")) <= allowed, r
    assert not ch.duplicated(["product_id", "effective_date"]).any()
    text = ch.to_csv()
    assert "EVT-" not in text and "event" not in text.lower()


def test_receipts_are_valued_at_the_shipment_month_rate(ctx, L, history):
    """Landed unit cost on the shipment date = supplier cost in force x that month's USD/CAD rate
    x (1 + freight rate in force + duty)."""
    ch = history["fact_cost_history"].assign(eff=lambda x: pd.to_datetime(x.effective_date).dt.date)
    po = L["orders"]
    imp = po[(po.kind != "domestic") & po.imported & (po.ship_date >= ctx.days[0]) & (po.ship_date <= ctx.days[-1])]
    for _, r in imp.drop_duplicates(["product_id", "ship_date"]).iloc[::97].iterrows():
        j = ctx.items.index[ctx.items.product_id == r.product_id][0]
        row = ch[(ch.product_id == r.product_id) & (ch.eff <= r.ship_date)].sort_values("eff").iloc[-1]
        rate = ctx.fx[pd.Period(r.ship_date, freq="M")]
        expect = np.floor(float(row.supplier_cost) * rate * (1 + float(row.inbound_freight_rate) + float(row.duty_tariff_rate))
                          * INV.SCALE + 0.5)
        assert ctx.landed[ctx.ext.index(r.ship_date), j] == expect


def test_deposit_fx_identity(ctx, L, inv):
    po = INV.purchase_records(ctx, L, inv["cost_history"])
    usd = po[(po.currency == "USD") & po.order_rate.notna() & po.ship_rate.notna()]
    assert len(usd)
    assert np.allclose(usd.deposit_cad + usd.balance_cad + usd.fx_gain_cad, usd.goods_cad)
    assert np.allclose(usd.fx_gain_cad, 0.30 * usd.supplier_value * (usd.ship_rate - usd.order_rate))


# ---------------------------------------------------------------- calibration and validation

def test_base_world_calibration_reproduces_the_frozen_values(cfg, ctx, params, tables):
    """The base world has no events: costs are the opening cost rows at the real exchange rate."""
    c = INV.make_context(cfg, params, tables, ctx.items, tables["fact_cost_history"], plan=ctx.plan)
    r = INV.calibrate_base_world(c, params)
    assert r["cover_days"] == pytest.approx(params.value("IN-05"), abs=0.01)
    assert r["shrink_rate_pct"] == pytest.approx(params.value("IN-12"), abs=0.005)
    assert 45 <= r["imported_share_pct"] <= 52, "MP-13 on the base world"
    assert 1.07 <= r["holiday_build"] <= 1.31, "WC-07 on the base world"


def test_fy2026_band_measures_are_reported(ctx, L, net_sales_day):
    """WC-07, WC-08, MP-08 and SE-08 are probabilistic bands (failure rates in the parameter rows); a seed
    outside one is reported, not retuned. Here: the measures exist and are finite."""
    m = INV.fy_metrics(ctx, L, net_sales_day)
    assert all(np.isfinite(m[k]) for k in ("turns", "holiday_build", "shrink_pct_sales", "gross_margin_pct"))


def test_seed_validation_record_matches_documented_rates(params):
    """The 100-seed record: hard gates pass on every seed; band failure counts equal those documented."""
    from kettlerock_engine.config import ENGINE_ROOT
    d = pd.read_csv(ENGINE_ROOT / "validation" / "inventory_seed_validation.csv")
    assert len(d) == 100
    assert (d.negative_stock_days == 0).all()
    assert (d.emergency_share_pct_from_fy2026 < 2).all() and (d.emergency_item_month_pct_from_fy2026 < 1).all()
    out = lambda c, lo, hi: int(((d[c] < lo) | (d[c] > hi)).sum())
    for pid, col, lo, hi in [("WC-08", "fy2026_turns", 3.8, 4.8), ("WC-07", "fy2026_holiday_build", 1.07, 1.31),
                             ("MP-08", "fy2026_shrink_pct_sales", 1.3, 1.7), ("SE-08", "fy2026_gross_margin_pct", 40, 42)]:
        assert f"{out(col, lo, hi)} of 100 test seeds" in params.row(pid)["validation_target"], pid


def test_counterfactual_seasonal_stock_outs_are_reported(ctx, L, inv):
    cf = INV.seasonal_counterfactual(ctx, L, inv["sold"], inv["returned"])
    assert len(cf) and {"stock_out_weeks", "unmet_units", "buy_units"} <= set(cf.columns)
    assert (cf.unmet_units >= 0).all()


def test_same_seed_same_inventory(cfg, params, tables, traffic_components, sales_components, test_sealed_bytes, history):
    from conftest import TEST_SEED
    from kettlerock_engine.traffic import read_sealed
    from kettlerock_engine.world import seed_from_hex
    again = INV.generate_inventory(cfg, params, tables, traffic_components, sales_components, seed_from_hex(TEST_SEED),
                                   read_sealed(test_sealed_bytes).events)
    pd.testing.assert_frame_equal(INV.publish_inventory(again["context"], again["ledger"], tables),
                                  history["fact_inventory_month"])


def test_code_constants_match_parameter_text(params):
    t = lambda pid: params.row(pid)["central_value"]
    assert f"last {INV.FORECAST_WEEKS} complete weeks" in t("IN-01")
    assert f"ordered {INV.IMPORT_ORDER_WEEKS} weeks before the first day of the arrival month" in t("IN-06")
    assert f"shipped {INV.WC05_WEEKS} weeks before it" in t("IN-06")
    assert (f"ordered {INV.SEASONAL_ORDER_WEEKS} weeks before the window opens, shipped at {INV.SEASONAL_SHIP_WEEKS} "
            f"weeks, arriving at {INV.SEASONAL_ARRIVAL_WEEKS} weeks") in t("IN-07")
    assert INV.SEASONAL_ORDER_WEEKS - INV.SEASONAL_ARRIVAL_WEEKS == INV.IMPORT_ORDER_WEEKS
    assert INV.SEASONAL_SHIP_WEEKS - INV.SEASONAL_ARRIVAL_WEEKS == INV.WC05_WEEKS
    assert params.value("WC-04") + params.value("WC-05") == INV.IMPORT_ORDER_WEEKS
    assert params.value("WC-06") == INV.SEASONAL_ARRIVAL_WEEKS
    for name in INV.HOLIDAY_WINDOWS:
        assert name in t("IN-07")
