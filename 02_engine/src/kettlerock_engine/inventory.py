"""Milestone 5: cost of goods and inventory, built on Milestone 4's sales.

Inventory is one company-wide ledger per item (stores and distribution centre pooled), run day by day
from the start of FY2025 to the Q3 FY2027 close. Orders are placed from forecasts that use only what a
buyer knows on the order date: observed sales before that date and the public plan (IN-01 to IN-04).

The day, in order (IN-09): opening stock, scheduled receipts, an emergency receipt covering exactly
any shortfall, sales, returns. Shrink is booked at month end, capped at the pre-shrink closing stock.

Costing is a periodic weighted average per item and fiscal month (IN-10): every unit sold, returned,
shrunk or written off in the month is costed at (opening value + receipts at cost) / (opening units +
received units). All cost amounts are kept as whole multiples of $0.0001, so every sum ties exactly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .params import Params
from .sales import CATS, Window, seasonal_windows, item_table, calibrate, bucket_weights, _month_vec
from .traffic import ramp_factor, _month_index, REMODEL_CLOSED_DAYS, history_window
from .world import stream, SUPPLIER, FREIGHT

SCALE = 10_000                     # cost amounts in units of $0.0001

# Rules stated in the parameter file; the tests check this text matches
FORECAST_WEEKS = 13                # IN-01: run-rate window, complete weeks before the order date
IMPORT_ORDER_WEEKS = 13            # IN-06: order to arrival (WC-04 + WC-05)
SEASONAL_ORDER_WEEKS = 23          # IN-07: order at T - 23 weeks, ship at T - 15, arrive at T - 10
SEASONAL_SHIP_WEEKS = 15
SEASONAL_ARRIVAL_WEEKS = 10
WC05_WEEKS = 5                     # WC-05: shipment to arrival
HOLIDAY_WINDOWS = ("Halloween", "Christmas")
CHANGE_REASONS = ("opening cost", "supplier cost change", "freight rate change")


# ---------------------------------------------------------------- the public plan (IN-04)

def public_transactions(params: Params, tables: dict, start: date, end: date) -> pd.Series:
    """Company transactions on the public plan: 705 x format x ramp x day of week x month for every
    store scheduled to trade, zero on planned remodel closure days. Store strength 1, no growth, no
    trade-down, no events. Holiday closures move demand between days without changing a month's total
    (TR-02), so the plan carries them at month level."""
    days = pd.date_range(start, end, freq="D")
    d = days.date
    dow = params.vector("DS-03") * 7
    weekday = pd.Series(days.day_name()).map(dow).to_numpy()
    season = pd.Series(days.month).map(_month_index(params)).to_numpy()
    total = np.zeros(len(days))
    for _, s in tables["dim_store"].iterrows():
        open_d = date.fromisoformat(str(s.open_date))
        age = np.array([(x - open_d).days for x in d], dtype=float)
        on = age >= 0
        base = params.value("SE-07") * (params.value("SE-04") if s.format == "compact" else 1.0)
        f = np.where(on, base * ramp_factor(np.maximum(age, 0)), 0.0)
        reopen = str(s.remodel_reopen_date)
        if reopen not in ("", "nan", "None"):
            r = date.fromisoformat(reopen)
            closed = np.array([(r - timedelta(days=REMODEL_CLOSED_DAYS)) <= x < r for x in d])
            f[closed] = 0.0
        total += f
    return pd.Series(total * weekday * season, index=d)


@dataclass
class Plan:
    """Public plan units per bucket per day (company), and the store-count index used by F3."""
    units: pd.DataFrame              # rows: days; columns: Consumables, General merchandise, window|full, window|clear
    windows: list
    calibration: object


def public_plan(params: Params, tables: dict, start: date, end: date) -> Plan:
    trx = public_transactions(params, tables, start, end)
    items = item_table(params, tables["dim_product"], 0)
    items["popularity"] = 1.0 / items.groupby("group").product_id.transform("size")    # equal shares (IN-04)
    windows = seasonal_windows(range(start.year - 1, end.year + 1))
    dd = tables["dim_date"].assign(d=pd.to_datetime(tables["dim_date"].date).dt.date)
    fy = dd[dd.fiscal_year == 2026].d
    cal = calibrate(params, items, windows, trx, (fy.min(), fy.max()))
    dates = np.array(trx.index)
    W = bucket_weights(dates, windows, cal, _month_vec(params, "DS-05"), _month_vec(params, "DS-06"))
    S = W.div(W.sum(axis=1), axis=0)
    units = S.mul(trx.to_numpy() * cal.units_per_transaction, axis=0)
    return Plan(units, windows, cal)


# ---------------------------------------------------------------- costs (fact_cost_history)

def build_cost_history(tables: dict, sealed_events: pd.DataFrame) -> pd.DataFrame:
    """Opening cost rows plus ordinary supplier-cost and freight-rate changes, with neutral labels."""
    p = tables["dim_product"]
    rows = [tables["fact_cost_history"]]
    for _, e in sealed_events.iterrows():
        if e.type == SUPPLIER:
            items = p[p.department_id == e.department_id]
            up = 1 + float(e.cost_increase_pct) / 100
            rows.append(pd.DataFrame({
                "product_id": items.product_id, "effective_date": e.start_date,
                "supplier_cost": (items.base_supplier_cost.astype(float) * up).map(lambda x: f"{x:.4f}"),
                "supplier_currency": items.supplier_currency, "inbound_freight_rate": items.inbound_freight_rate,
                "duty_tariff_rate": items.duty_tariff_rate, "change_reason": "supplier cost change"}))
        elif e.type == FREIGHT:
            items = p[p.import_flag.astype(int) == 1]
            up = 1 + float(e.freight_increase_pct) / 100
            back = (date.fromisoformat(e.end_date) + timedelta(days=1)).isoformat()
            for eff, mult in ((e.start_date, up), (back, 1.0)):
                rows.append(pd.DataFrame({
                    "product_id": items.product_id, "effective_date": eff, "supplier_cost": None,
                    "supplier_currency": items.supplier_currency,
                    "inbound_freight_rate": (items.inbound_freight_rate.astype(float) * mult).map(lambda x: f"{x:.4f}"),
                    "duty_tariff_rate": items.duty_tariff_rate, "change_reason": "freight rate change"}))
    ch = pd.concat(rows, ignore_index=True)
    # a freight row carries the supplier cost in force on its date; a supplier row keeps the freight rate in force
    ch["order"] = ch.change_reason.map({r: k for k, r in enumerate(CHANGE_REASONS)})
    ch = ch.sort_values(["product_id", "effective_date", "order"]).drop(columns="order").reset_index(drop=True)
    out = []
    for pid, g in ch.groupby("product_id", sort=True):
        cost, freight = None, None
        for _, r in g.iterrows():
            if r.change_reason == "opening cost":
                cost, freight = r.supplier_cost, r.inbound_freight_rate
            elif r.change_reason == "supplier cost change":
                cost = r.supplier_cost
            else:
                freight = r.inbound_freight_rate
            out.append({**r.to_dict(), "supplier_cost": cost, "inbound_freight_rate": freight})
    out = pd.DataFrame(out)
    # changes on the same date for the same item become one row (the costs in force after both)
    reasons = out.groupby(["product_id", "effective_date"], sort=False).change_reason.agg("; ".join)
    out = out.groupby(["product_id", "effective_date"], sort=False).last().reset_index()
    out["change_reason"] = reasons.to_numpy()
    return out[list(tables["fact_cost_history"].columns)]


def usdcad(sources_dir) -> dict:
    fx = pd.read_csv(sources_dir / "usdcad_monthly_2024_2026.csv")
    return {pd.Period(m, freq="M"): float(v) for m, v in zip(fx.month, fx.usdcad_monthly_avg)}


def landed_cost_table(cost_history: pd.DataFrame, items: pd.DataFrame, fx: dict, days: list[date]) -> np.ndarray:
    """Landed unit cost in $0.0001 per day and item: supplier cost (imports at the month's USD/CAD rate)
    x (1 + inbound freight rate + duty and tariff rate). Days with no exchange rate are left at -1."""
    out = np.full((len(days), len(items)), -1, dtype=np.int64)
    day_idx = {d: k for k, d in enumerate(days)}
    rate = np.array([fx.get(pd.Period(d, freq="M"), np.nan) for d in days])
    ch = cost_history.assign(eff=pd.to_datetime(cost_history.effective_date).dt.date)
    for j, it in items.reset_index(drop=True).iterrows():
        g = ch[ch.product_id == it.product_id].sort_values("eff")
        cost = np.full(len(days), np.nan)
        freight = np.full(len(days), np.nan)
        for _, r in g.iterrows():
            k0 = next((k for k, d in enumerate(days) if d >= r.eff), len(days))
            cost[k0:] = float(r.supplier_cost)
            freight[k0:] = float(r.inbound_freight_rate)
        duty = float(it.duty_tariff_rate)
        fxr = rate if it.supplier_currency == "USD" else np.ones(len(days))
        lc = cost * fxr * (1 + freight + duty)
        ok = ~np.isnan(lc)
        out[ok, j] = np.floor(lc[ok] * SCALE + 0.5).astype(np.int64)
    return out


# ---------------------------------------------------------------- the ledger

@dataclass
class Context:
    """Everything the ledger reads that does not depend on the realised sales."""
    days: list                       # history days
    ext: list                        # extended calendar (history plus margins) for orders and the plan
    off: int                         # index of the first history day in ext
    items: pd.DataFrame
    plan: Plan
    landed: np.ndarray               # landed cost per ext day and item, $0.0001
    base_landed: np.ndarray          # opening cost row, $0.0001
    months: pd.DataFrame             # fiscal months on ext: key, start, end
    month_of_day: np.ndarray         # fiscal month key per history day
    windows: list
    store_stock: np.ndarray          # units per item per store (IN-08)
    store_open: np.ndarray           # open dates of all stores
    fx: dict
    cover_days: float
    buffer: float
    expedite: float
    shrink_rate: float
    rebate_rate: float
    deposit_share: float
    other_arrival_weeks: float | None = None      # IN-07b: non-holiday windows (None: same as holiday goods)
    start_share: np.ndarray | None = None         # IN-04: item shares known before the history (None: equal)

    def seasonal_dates(self, w: Window) -> tuple[date, date, date]:
        """Order, shipment and arrival dates of a window's buy (IN-07)."""
        if w.name in HOLIDAY_WINDOWS or self.other_arrival_weeks is None:
            arr = w.start - timedelta(weeks=SEASONAL_ARRIVAL_WEEKS)
        else:
            arr = w.start - timedelta(weeks=self.other_arrival_weeks)
        return arr - timedelta(weeks=IMPORT_ORDER_WEEKS), arr - timedelta(weeks=WC05_WEEKS), arr


def make_context(cfg, params: Params, tables: dict, items: pd.DataFrame, cost_history: pd.DataFrame,
                 plan: Plan | None = None) -> Context:
    start, end = history_window(tables["dim_date"], cfg.history_last_fiscal_year, cfg.history_last_fiscal_quarter)
    ext_start, ext_end = start - timedelta(days=200), end + timedelta(days=200)
    ext = [ext_start + timedelta(days=k) for k in range((ext_end - ext_start).days + 1)]
    days = [d for d in ext if start <= d <= end]
    plan = plan or public_plan(params, tables, ext_start, ext_end)
    fx = usdcad(cfg.calibration_sources)
    landed = landed_cost_table(cost_history, items, fx, ext)
    base_landed = np.floor(items.base_landed_cost_cad.astype(float).to_numpy() * SCALE + 0.5).astype(np.int64)

    dd = tables["dim_date"].assign(d=pd.to_datetime(tables["dim_date"].date).dt.date)
    dd["key"] = dd.fiscal_year * 100 + dd.fiscal_month
    months = dd.groupby("key").d.agg(["min", "max"]).rename(columns={"min": "start", "max": "end"}).reset_index()
    mk = dd.set_index("d").key
    month_of_day = np.array([mk[d] for d in days])

    # IN-08: store stock per store, the new-store opening inventory (SE-15) at base landed cost, spread over the
    # non-seasonal items in proportion to their public-plan units (equal shares within each category)
    non_seasonal = (items.category != "Seasonal").to_numpy()
    fy = dd[dd.fiscal_year == 2026].d
    plan_fy = plan.units.loc[[d for d in plan.units.index if fy.min() <= d <= fy.max()]]
    unit_w = np.zeros(len(items))
    for c in CATS[:2]:
        m = (items.category == c).to_numpy()
        unit_w[m] = plan_fy[c].sum() / m.sum()
    value_w = unit_w * base_landed / SCALE * non_seasonal
    store_stock = params.value("SE-15") * value_w / value_w.sum() / (base_landed / SCALE)
    store_stock[~non_seasonal] = 0.0
    store_open = pd.to_datetime(tables["dim_store"].open_date).dt.date.to_numpy()
    return Context(days, ext, ext.index(start), items.reset_index(drop=True), plan, landed, base_landed, months,
                   month_of_day, plan.windows, store_stock, store_open, fx,
                   cover_days=params.value("IN-05"), buffer=params.value("IN-07a") / 100,
                   expedite=params.value("IN-11") / 100, shrink_rate=params.value("IN-12") / 100,
                   rebate_rate=params.value("MP-12") / 100, deposit_share=params.value("WC-02") / 100,
                   other_arrival_weeks=params.value("IN-07b"),
                   # IN-04: management's item mix from trading before FY2025, fixed with the catalogue when the
                   # world is drawn; never estimated from FY2025-FY2027 sales
                   start_share=items.popularity.to_numpy(dtype=float))


def _last_saturday_before(d: date) -> date:
    x = d - timedelta(days=1)
    return x - timedelta(days=(x.weekday() - 5) % 7)


class Forecaster:
    """IN-01 to IN-04. Reads observed net units only for days before the order date; never receipts."""

    def __init__(self, ctx: Context, net: np.ndarray):
        self.ctx, self.net = ctx, net                     # net: history days x items (sold - returned)
        self.start_share = ctx.start_share
        self.cum = np.vstack([np.zeros((1, net.shape[1])), np.cumsum(net, axis=0)])
        self.plan_cum = {c: np.concatenate([[0.0], np.cumsum(ctx.plan.units[c].to_numpy())])
                         for c in ctx.plan.units.columns}
        self.start = ctx.days[0]
        self.cat = ctx.items.category.to_numpy()
        self.group = ctx.items.group.to_numpy()

    def _plan(self, col, a: date, b: date) -> float:     # plan units on [a, b]
        i, j = self.ctx.ext.index(a), self.ctx.ext.index(b)
        return float(self.plan_cum[col][j + 1] - self.plan_cum[col][i])

    def _actual(self, a: date, b: date) -> np.ndarray:   # observed net units per item on [a, b]
        i, j = (a - self.start).days, (b - self.start).days
        return self.cum[j + 1] - self.cum[i]

    def regular(self, tau: date, a: date, b: date) -> tuple[np.ndarray, str]:
        """Forecast units per non-seasonal item for [a, b], made on tau (zero for seasonal items)."""
        out = np.zeros(len(self.cat))
        sat = _last_saturday_before(tau)
        first = sat - timedelta(weeks=FORECAST_WEEKS) + timedelta(days=1)
        method = "F1" if first >= self.start else "F4"
        act = self._actual(first, sat) if method == "F1" else None
        for c in CATS[:2]:
            m = self.cat == c
            plan_ab = self._plan(c, a, b)
            if method == "F1":
                tot = act[m].sum()
                ratio = tot / self._plan(c, first, sat)
                share = act[m] / tot if tot > 0 else np.full(m.sum(), 1 / m.sum())
                out[m] = ratio * plan_ab * share
            else:
                out[m] = plan_ab * self._start(m)
        return out, method

    def _start(self, m: np.ndarray) -> np.ndarray:
        """IN-04: item shares within a bucket before history exists: prior management knowledge, else equal."""
        if self.start_share is None:
            return np.full(m.sum(), 1 / m.sum())
        return self.start_share[m] / self.start_share[m].sum()

    def seasonal(self, tau: date, w: Window) -> tuple[np.ndarray, str]:
        """Forecast units per item of window w (full price and clearance), made on tau."""
        out = np.zeros(len(self.cat))
        m = self.group == w.name
        this = self._plan(f"{w.key}|full", w.start, w.end) + self._plan(f"{w.key}|clear", w.clr_start, w.clr_end)
        last = next((x for x in self.ctx.windows if x.name == w.name and x.year == w.year - 1), None)
        if last is not None and last.start >= self.start and last.clr_end < tau:
            act = self._actual(last.start, last.clr_end)[m]
            plan_last = (self._plan(f"{last.key}|full", last.start, last.end)
                         + self._plan(f"{last.key}|clear", last.clr_start, last.clr_end))
            tot = act.sum()
            share = act / tot if tot > 0 else np.full(m.sum(), 1 / m.sum())
            out[m] = tot * this / plan_last * share
            return out, "F3"
        out[m] = this * self._start(m)
        return out, "F4"


def _round_units(x: np.ndarray) -> np.ndarray:
    return np.floor(np.maximum(x, 0) + 0.5).astype(np.int64)


def run_ledger(ctx: Context, sold: np.ndarray, returned: np.ndarray, seed: int | None = None,
               expected_shrink: bool = False, emergency: bool = True) -> dict:
    """The daily item ledger. sold and returned are history days x items (company totals)."""
    n_d, n_i = sold.shape
    E = len(ctx.ext)
    off = ctx.off
    items = ctx.items
    imported = items.import_flag.astype(int).to_numpy() == 1
    seasonal = (items.category == "Seasonal").to_numpy()
    regular = ~seasonal
    net = sold - returned
    fc = Forecaster(ctx, net)
    landed = ctx.landed
    float_units = not np.issubdtype(sold.dtype, np.integer)
    dtype = float if float_units else np.int64

    arrive = np.zeros((E, n_i), dtype=dtype)          # units reaching stock (on hand) per ext day
    own_u = np.zeros((E, n_i), dtype=dtype)           # units taking ownership per ext day
    own_v = np.zeros((E, n_i), dtype=np.int64)        # their value, $0.0001
    orders = []                                       # internal purchase records (for payables and FX)

    months = ctx.months
    mstart = dict(zip(months.key, months.start))
    mend = dict(zip(months.key, months.end))
    keys = list(months.key)
    next_key = dict(zip(keys[:-1], keys[1:]))
    hist_start, hist_end = ctx.days[0], ctx.days[-1]

    def stores_by(d: date) -> int:
        return int((ctx.store_open <= d).sum())

    def target(tau: date, nk: int) -> np.ndarray:
        """IN-05, IN-08: closing cover for the month before fiscal month nk: store stock for every store
        trading by the end of month nk, plus cover days of month nk's forecast daily demand."""
        f_next, _ = fc.regular(tau, mstart[nk], mend[nk])
        days_next = (mend[nk] - mstart[nk]).days + 1
        return ctx.store_stock * stores_by(mend[nk]) + ctx.cover_days * f_next / days_next

    def lc(d: date) -> np.ndarray:
        k = ctx.ext.index(d)
        return landed[k] if landed[k].min() >= 0 else None

    def place(kind, tau, ship, arr, qty, method, window=None):
        k_ship, k_arr = ctx.ext.index(ship), ctx.ext.index(arr)
        arrive[k_arr] += qty
        own_u[k_ship] += qty
        if ship < hist_start:
            val = qty * ctx.base_landed                  # owned before the history: opening cost row
        else:
            c = lc(ship)
            val = None if c is None else np.floor(qty * c + 0.5).astype(np.int64) if float_units else qty * c
        if val is not None:
            own_v[k_ship] += val
        for j in np.nonzero(qty)[0]:
            orders.append((kind, items.product_id.iat[j], tau, ship, arr, qty[j], method, window, bool(imported[j])))

    on_order = lambda tau, mask: arrive[ctx.ext.index(tau):].sum(axis=0) * mask

    # ---- orders placed before the history begins: the steady-state import pipeline and earlier seasonal buys,
    # sized on the public plan (IN-04)
    first_key = ctx.month_of_day[0]
    for key in keys:
        A = mstart[key]
        tau = A - timedelta(weeks=IMPORT_ORDER_WEEKS)
        if tau < hist_start <= A:
            f, _ = fc.regular(hist_start, A, mend[key])
            place("import", tau, A - timedelta(weeks=WC05_WEEKS), A, _round_units(f) * (imported & regular), "F4")
    for w in ctx.windows:
        tau, ship, arr = ctx.seasonal_dates(w)
        if tau < hist_start and w.clr_end >= hist_start:
            f, _ = fc.seasonal(hist_start, w)
            place("seasonal", tau, ship, arr, _round_units(f * (1 + ctx.buffer)), "F4", w.key)

    # opening stock: regular items on hand at their cover target, as if the month before the history had
    # closed on target; seasonal buys already received; goods shipped before the history are in transit.
    # Everything owned at the start is valued at the opening cost row.
    k0 = off
    on_hand = (_round_units(target(hist_start, first_key)) * regular).astype(dtype) + arrive[:k0].sum(axis=0)
    in_transit = (own_u[:k0].sum(axis=0) - arrive[:k0].sum(axis=0)).astype(dtype)
    open_units = on_hand + in_transit
    own_u[:k0] = 0
    own_v[:k0] = 0

    # ---- daily schedule lookups
    order_days_regular = {mstart[k]: k for k in keys if hist_start <= mstart[k] <= hist_end}
    import_days = {}
    for key in keys:
        tau = mstart[key] - timedelta(weeks=IMPORT_ORDER_WEEKS)
        if hist_start <= tau <= hist_end:
            import_days[tau] = key
    seasonal_days = {}
    for w in ctx.windows:
        tau = ctx.seasonal_dates(w)[0]
        if hist_start <= tau <= hist_end:
            seasonal_days.setdefault(tau, []).append(w)
    clear_end = {}
    for w in ctx.windows:
        if hist_start <= w.clr_end <= hist_end:
            clear_end.setdefault(w.clr_end, []).append(w)

    em_u = np.zeros((n_d, n_i), dtype=dtype)
    em_v = np.zeros((n_d, n_i), dtype=np.int64)
    wo_u = np.zeros((n_d, n_i), dtype=dtype)
    shrink_u = np.zeros((n_d, n_i), dtype=dtype)
    on_hand_end = np.zeros((n_d, n_i), dtype=dtype)
    in_transit_end = np.zeros((n_d, n_i), dtype=dtype)
    rng = stream(seed, "shrink") if seed is not None else None
    month_rows = []
    wac_by_month = {}
    month_net = np.zeros(n_i, dtype=dtype)
    open_value = open_units * ctx.base_landed if not float_units else np.floor(open_units * ctx.base_landed + 0.5).astype(np.int64)
    m_open_u, m_open_v = open_units.copy(), open_value.copy()
    rec_u = np.zeros(n_i, dtype=dtype)
    rec_v = np.zeros(n_i, dtype=np.int64)
    rec_em_v = np.zeros(n_i, dtype=np.int64)
    m_wo_u = np.zeros(n_i, dtype=dtype)
    first_day_of_month = True

    for t, d in enumerate(ctx.days):
        k = off + t
        # orders are placed at the start of the day on what is known: stock on hand and on order now,
        # observed sales before today, the public plan
        if d in order_days_regular:
            key = order_days_regular[d]
            f, method = fc.regular(d, d, mend[key])
            need = f + target(d, next_key[key]) - on_hand - on_order(d, 1)
            qty = _round_units(need) * (regular & ~imported)
            weeks = ((mend[key] - d).days + 1) // 7
            base_part, rem = qty // weeks, qty % weeks
            for wk in range(weeks):
                part = base_part + (wk < rem)
                dd_ = d + timedelta(weeks=wk)
                place("domestic", d, dd_, dd_, part.astype(dtype), method)
        if d in import_days:
            key = import_days[d]
            A = mstart[key]
            f, method = fc.regular(d, d, mend[key])
            need = f + target(d, next_key[key]) - on_hand - on_order(d, 1)
            qty = _round_units(need) * (regular & imported)
            place("import", d, A - timedelta(weeks=WC05_WEEKS), A, qty.astype(dtype), method)
        for w in seasonal_days.get(d, []):
            f, method = fc.seasonal(d, w)
            _, ship, arr = ctx.seasonal_dates(w)
            place("seasonal", d, ship, arr, _round_units(f * (1 + ctx.buffer)).astype(dtype), method, w.key)

        # the day: receipts, emergency receipt for any shortfall, sales, returns
        rec_u += own_u[k]
        rec_v += own_v[k]
        on_hand = on_hand + arrive[k]
        in_transit = in_transit + own_u[k] - arrive[k]
        gap = np.maximum(sold[t] - on_hand, 0) if emergency else np.zeros(n_i, dtype=dtype)
        if gap.any():
            c = landed[k]
            unit = np.floor(c * (1 + ctx.expedite) + 0.5).astype(np.int64)
            em_u[t] = gap
            em_v[t] = np.floor(gap * unit + 0.5).astype(np.int64) if float_units else gap * unit
            on_hand = on_hand + gap
            rec_u += gap
            rec_v += em_v[t]
            rec_em_v += em_v[t]
        on_hand = on_hand - sold[t] + returned[t]
        month_net += net[t]
        for w in clear_end.get(d, []):                 # IN-13: unsold seasonal stock is written off
            m = (items.group == w.name).to_numpy()
            wo_u[t, m] = on_hand[m]
            m_wo_u += wo_u[t]
            on_hand = np.where(m, 0, on_hand)

        last_of_month = t == n_d - 1 or ctx.month_of_day[t + 1] != ctx.month_of_day[t]
        if last_of_month:
            # IN-12: shrink units on the month's net units sold, capped at the pre-shrink closing stock
            base = np.maximum(month_net, 0)
            if expected_shrink:
                sh = np.minimum(base * ctx.shrink_rate, np.maximum(on_hand, 0))
            else:
                sh = np.minimum(rng.binomial(base.astype(np.int64), ctx.shrink_rate), np.maximum(on_hand, 0))
            shrink_u[t] = sh
            on_hand = on_hand - sh
            # IN-10: periodic weighted average for the month
            den = m_open_u + rec_u
            num = m_open_v + rec_v
            prev = wac_by_month[list(wac_by_month)[-1]] if wac_by_month else ctx.base_landed
            wac = np.where(den > 0, np.floor(num / np.where(den > 0, den, 1) + 0.5), prev).astype(np.int64)
            key = ctx.month_of_day[t]
            wac_by_month[key] = wac
            r = lambda u: (np.floor(u * wac + 0.5).astype(np.int64) if float_units else (u * wac).astype(np.int64))
            cogs_v, shrink_v, wo_v = r(month_net), r(sh), r(m_wo_u)
            close_u = m_open_u + rec_u - month_net - sh - m_wo_u
            close_v = m_open_v + rec_v - cogs_v - shrink_v - wo_v
            empty = np.isclose(close_u, 0) if float_units else close_u == 0
            round_v = np.where(empty, close_v, 0)           # IN-10: reconciliation adjustment, not a cost
            close_v = close_v - round_v
            it_u = np.maximum(in_transit, 0)
            month_rows.append({"key": key, "open_u": m_open_u.copy(), "open_v": m_open_v.copy(), "rec_u": rec_u.copy(),
                               "rec_v": rec_v.copy(), "rec_em_v": rec_em_v.copy(), "net_u": month_net.copy(),
                               "cogs_v": cogs_v, "shrink_u": sh, "shrink_v": shrink_v, "wo_u": m_wo_u.copy(),
                               "wo_v": wo_v, "round_v": round_v, "close_u": close_u, "close_v": close_v, "on_hand": on_hand.copy(),
                               "in_transit_u": it_u, "wac": wac})
            m_open_u, m_open_v = close_u.copy(), close_v.copy()
            rec_u = np.zeros(n_i, dtype=dtype); rec_v = np.zeros(n_i, dtype=np.int64)
            rec_em_v = np.zeros(n_i, dtype=np.int64); m_wo_u = np.zeros(n_i, dtype=dtype)
            month_net = np.zeros(n_i, dtype=dtype)
        on_hand_end[t] = on_hand
        in_transit_end[t] = in_transit

    po = pd.DataFrame(orders, columns=["kind", "product_id", "order_date", "ship_date", "arrival_date", "units",
                                       "method", "window", "imported"])
    return {"months": month_rows, "wac": wac_by_month, "emergency_units": em_u, "emergency_value": em_v,
            "write_off_units": wo_u, "shrink_units": shrink_u, "on_hand": on_hand_end, "in_transit": in_transit_end,
            "orders": po, "opening_units": open_units, "opening_value": open_value}


# ---------------------------------------------------------------- the base world (calibration of IN-05 and IN-12)

def base_world_demand(ctx: Context, params: Params) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Expected company units per history day and item on the public plan (equal item shares within each
    bucket, no events, no noise), with returns at MP-11; and expected net sales per day."""
    items = ctx.items
    idx = [ctx.ext.index(d) for d in ctx.days]
    U = ctx.plan.units.iloc[idx].reset_index(drop=True)
    full = np.zeros((len(idx), len(items)))
    clear = np.zeros((len(idx), len(items)))
    grp = items.group.to_numpy()
    for col in U.columns:
        name = col if col in CATS[:2] else col.split("|")[0]
        m = grp == name
        target = clear if col.endswith("|clear") else full
        target[:, m] += U[col].to_numpy()[:, None] / m.sum()
    r, disc = params.value("MP-11") / 100, params.value("MP-10") / 100
    price = items.price_cents.to_numpy() / 100
    cprice = items.clearance_cents.to_numpy() / 100
    sold = full + clear
    net_sales = ((full * price * (1 - disc) + clear * cprice) * (1 - r)).sum(axis=1)
    return sold, sold * r, net_sales


def fy_metrics(ctx: Context, ledger: dict, net_sales_day: np.ndarray, fiscal_year: int = 2026) -> dict:
    """Validation measures for one fiscal year: turns, holiday build, shrink, gross margin, imported share."""
    M = [m for m in ledger["months"] if m["key"] // 100 == fiscal_year]
    imp = ctx.items.import_flag.astype(int).to_numpy() == 1
    lcus = sum(m["cogs_v"] for m in M)
    shrink = sum(m["shrink_v"].sum() for m in M)
    wd = sum(m["wo_v"].sum() for m in M)
    pre = lcus.sum() + shrink + wd
    cogs = pre - np.floor(pre * ctx.rebate_rate + 0.5)
    ns = net_sales_day[np.array([k // 100 == fiscal_year for k in ctx.month_of_day])].sum()
    close = {m["key"] % 100: m["close_v"].sum() for m in M}
    return {"turns": cogs / np.mean(list(close.values())),
            "holiday_build": close[9] / close[12] if 9 in close and 12 in close else np.nan,
            "shrink_pct_sales": 100 * shrink / SCALE / ns,
            "gross_margin_pct": 100 * (1 - cogs / SCALE / ns),
            "imported_share_pct": 100 * lcus[imp].sum() / lcus.sum(),
            "cogs": cogs / SCALE, "net_sales": ns, "average_inventory": np.mean(list(close.values())) / SCALE}


def calibrate_base_world(ctx: Context, params: Params, target_turns: float | None = None,
                         target_shrink_pct: float | None = None) -> dict:
    """IN-05 and IN-12 on the FY2026 base world: cover days so that turns equal WC-08, and the shrink unit
    rate so that shrink cost equals MP-08 of net sales. Solved once; the results are frozen in the file."""
    ctx.start_share = None                                 # the base world has equal item popularity throughout
    target_turns = target_turns or params.value("WC-08")
    target_shrink_pct = target_shrink_pct or params.value("MP-08")
    sold, returned, ns = base_world_demand(ctx, params)
    lo, hi = 0.0, 60.0
    for _ in range(40):
        for _ in range(3):                                 # shrink rate given cover, then cover given shrink
            L = run_ledger(ctx, sold, returned, expected_shrink=True)
            m = fy_metrics(ctx, L, ns)
            ctx.shrink_rate *= target_shrink_pct / m["shrink_pct_sales"]
        ctx.cover_days = (lo + hi) / 2
        L = run_ledger(ctx, sold, returned, expected_shrink=True)
        m = fy_metrics(ctx, L, ns)
        if m["turns"] > target_turns:
            lo = ctx.cover_days
        else:
            hi = ctx.cover_days
        if hi - lo < 0.01:
            break
    return {"cover_days": ctx.cover_days, "shrink_rate_pct": 100 * ctx.shrink_rate, **m}


# ---------------------------------------------------------------- feasibility measures (IN-14, IN-15, IN-16)

def emergency_summary(ctx: Context, ledger: dict, from_key: int) -> dict:
    """Emergency receipts as a share of receipts at cost, and the share of eligible non-seasonal item-months
    (counted once if they receive at least one emergency receipt), from fiscal month from_key onward."""
    M = [m for m in ledger["months"] if m["key"] >= from_key]
    rec = sum(m["rec_v"].sum() for m in M)
    em = sum(m["rec_em_v"].sum() for m in M)
    regular = (ctx.items.category != "Seasonal").to_numpy()
    eu = ledger["emergency_units"]
    hits = n = 0
    for key in sorted(set(ctx.month_of_day)):
        if key < from_key:
            continue
        hits += int((eu[ctx.month_of_day == key][:, regular].sum(axis=0) > 0).sum())
        n += int(regular.sum())
    return {"emergency_share_pct": 100 * em / rec, "item_month_share_pct": 100 * hits / n, "item_months": n}


def seasonal_counterfactual(ctx: Context, ledger: dict, sold: np.ndarray, returned: np.ndarray) -> pd.DataFrame:
    """IN-16: for each seasonal buy, the weeks in which the window would have run out had emergency receipts
    been switched off, and the demand the buy would not have met. A diagnostic: no sale is changed."""
    po = ledger["orders"]
    buys = po[po.kind == "seasonal"].groupby(["window", "product_id"]).units.sum()
    pid = ctx.items.product_id.to_numpy()
    week = np.array([(d - ctx.days[0]).days // 7 for d in ctx.days])
    rows = []
    for w in ctx.windows:
        if w.key not in buys.index.get_level_values(0) or w.start < ctx.days[0] or w.clr_end > ctx.days[-1]:
            continue
        span = np.array([w.start <= d <= w.clr_end for d in ctx.days])
        for j in np.nonzero((ctx.items.group == w.name).to_numpy())[0]:
            buy = float(buys.get((w.key, pid[j]), 0))
            s, r = sold[span, j].astype(float), returned[span, j].astype(float)
            available = buy - np.concatenate([[0.0], np.cumsum(s - r)[:-1]])
            short = s > available
            rows.append({"window": w.key, "product_id": pid[j], "buy_units": buy, "net_units_sold": (s - r).sum(),
                         "unmet_units": max(0.0, (s - r).sum() - buy),
                         "stock_out_weeks": int(len(set(week[span][short])))})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- the generation step and the published tables

def company_daily(ctx: Context, traffic: pd.DataFrame, a: np.ndarray) -> np.ndarray:
    """Sum a store-day x item array to company day x item."""
    idx = pd.Index(ctx.days).get_indexer(traffic.date.to_numpy())
    out = np.zeros((len(ctx.days), a.shape[1]), dtype=np.int64)
    np.add.at(out, idx, a)
    return out


def generate_inventory(cfg, params: Params, tables: dict, traffic: pd.DataFrame, sales: dict, seed: int,
                       sealed_events: pd.DataFrame, plan: Plan | None = None) -> dict:
    """The ledger plus the internal records Milestone 6 reads: purchase records and store opening receipts."""
    cost_history = build_cost_history(tables, sealed_events)
    ctx = make_context(cfg, params, tables, sales["items_table"], cost_history, plan)
    sold = company_daily(ctx, traffic, sales["units_sold"])
    returned = company_daily(ctx, traffic, sales["units_returned"])
    ledger = run_ledger(ctx, sold, returned, seed=seed)
    return {"context": ctx, "ledger": ledger, "cost_history": cost_history, "sold": sold, "returned": returned,
            "purchases": purchase_records(ctx, ledger, cost_history),
            "store_openings": store_opening_receipts(ctx, ledger, tables)}


def purchase_records(ctx: Context, ledger: dict, cost_history: pd.DataFrame) -> pd.DataFrame:
    """Internal purchase records for Milestone 6 (payables, deposits and FX): one row per order line.
    Imports: a deposit (WC-02) paid on the order date at the order month's rate; the goods and the balance
    at the shipment month's rate; FX gain = deposit in USD x (shipment rate - order rate)."""
    po = ledger["orders"].copy()
    it = ctx.items.set_index("product_id")
    ch = cost_history.assign(eff=pd.to_datetime(cost_history.effective_date).astype("datetime64[us]")).sort_values("eff")
    po["ship_ts"] = pd.to_datetime(po.ship_date).astype("datetime64[us]")
    po = pd.merge_asof(po.sort_values("ship_ts"), ch[["product_id", "eff", "supplier_cost", "inbound_freight_rate"]],
                       left_on="ship_ts", right_on="eff", by="product_id", direction="backward")
    po["supplier_cost"] = po.supplier_cost.astype(float).fillna(po.product_id.map(it.base_supplier_cost.astype(float)))
    po["inbound_freight_rate"] = po.inbound_freight_rate.astype(float).fillna(po.product_id.map(it.inbound_freight_rate.astype(float)))
    po["duty_tariff_rate"] = po.product_id.map(it.duty_tariff_rate.astype(float))
    po["currency"] = po.product_id.map(it.supplier_currency)
    rate = lambda d: ctx.fx.get(pd.Period(d, freq="M"), np.nan)
    usd = po.currency == "USD"
    po["order_rate"] = np.where(usd, po.order_date.map(rate), 1.0)
    po["ship_rate"] = np.where(usd, po.ship_date.map(rate), 1.0)
    po["supplier_value"] = po.units * po.supplier_cost                      # in the supplier's currency
    po["deposit_cad"] = np.where(usd, ctx.deposit_share * po.supplier_value * po.order_rate, 0.0)
    po["balance_cad"] = np.where(usd, (1 - ctx.deposit_share) * po.supplier_value * po.ship_rate, po.supplier_value)
    po["goods_cad"] = po.supplier_value * po.ship_rate
    po["fx_gain_cad"] = np.where(usd, ctx.deposit_share * po.supplier_value * (po.ship_rate - po.order_rate), 0.0)
    po["freight_duty_cad"] = po.goods_cad * (po.inbound_freight_rate + po.duty_tariff_rate)
    return po.drop(columns=["ship_ts", "eff"]).sort_values(["order_date", "kind", "product_id", "ship_date"]).reset_index(drop=True)


def _month_frame(ctx: Context, ledger: dict) -> tuple[list, np.ndarray]:
    keys = [m["key"] for m in ledger["months"]]
    return keys, np.stack([m["wac"] for m in ledger["months"]])


def publish_inventory(ctx: Context, ledger: dict, tables: dict, scenario_id: str = "ACT") -> pd.DataFrame:
    """fact_inventory_month: category x fiscal month, at landed cost (all values to $0.0001).

    cost_rounding is a reconciliation adjustment (IN-10): it makes the rounded rows tie exactly and is
    excluded from cost of goods, gross margin and landed cost."""
    cat = ctx.items.category.to_numpy()
    cat_id = ctx.items.category_id.to_numpy()
    rows = []
    for m in ledger["months"]:
        for c in CATS:
            k = cat == c
            it_v = np.minimum(m["in_transit_u"] * m["wac"], np.maximum(m["close_v"], 0))
            lcus, sh, wd = m["cogs_v"][k].sum(), m["shrink_v"][k].sum(), m["wo_v"][k].sum()
            rebate = int(np.floor((lcus + sh + wd) * ctx.rebate_rate + 0.5))
            rows.append({"scenario_id": scenario_id, "fiscal_year": m["key"] // 100, "fiscal_month": m["key"] % 100,
                         "category_id": cat_id[k][0], "category": c,
                         "opening_inventory": m["open_v"][k].sum(), "receipts": m["rec_v"][k].sum(),
                         "emergency_receipts": m["rec_em_v"][k].sum(), "landed_cost_of_units_sold": lcus,
                         "shrink": sh, "write_downs": wd, "cost_rounding": m["round_v"][k].sum(),
                         "closing_inventory": m["close_v"][k].sum(),
                         "in_transit": int(it_v[k].sum()), "supplier_rebates": rebate,
                         "cost_of_goods": lcus + sh + wd - rebate})
    d = pd.DataFrame(rows)
    money = [c for c in d.columns if c not in ("scenario_id", "fiscal_year", "fiscal_month", "category_id", "category")]
    for c in money:
        d[c] = (d[c].astype(np.int64) / SCALE).map(lambda x: f"{x:.4f}")
    return d


def landed_cost_rows(ctx: Context, ledger: dict, traffic: pd.DataFrame, sales: dict) -> np.ndarray:
    """Landed cost of units sold per store-day row and item, $0.0001: net units x the month's average cost."""
    keys, W = _month_frame(ctx, ledger)
    month = dict(zip(ctx.days, ctx.month_of_day))
    mi = pd.Index(keys).get_indexer(traffic.date.map(month).to_numpy())
    net = (sales["units_sold"].astype(np.int64) - sales["units_returned"].astype(np.int64))
    return net * W[mi]


def add_cost_columns(published: dict, ctx: Context, ledger: dict, traffic: pd.DataFrame, sales: dict) -> dict:
    """Landed cost of units sold and product margin on the category-day and item-week tables."""
    lc = landed_cost_rows(ctx, ledger, traffic, sales)
    it = sales["items_table"]
    keys = traffic[["date_id", "store_id"]].reset_index(drop=True)
    cat = published["fact_sales_category_day"].copy()
    parts = []
    for c in CATS:
        m = (it.category == c).to_numpy()
        parts.append(pd.DataFrame({"date_id": keys.date_id, "store_id": keys.store_id,
                                   "category_id": it[m].category_id.iloc[0], "lc": lc[:, m].sum(axis=1)}))
    lcd = pd.concat(parts)
    cat = cat.merge(lcd, on=["date_id", "store_id", "category_id"], how="left", validate="one_to_one")
    cat["landed_cost_of_units_sold"] = (cat.lc / SCALE).map(lambda x: f"{x:.4f}")
    cat["product_margin"] = ((np.round(cat.net_sales * 100).astype(np.int64) * 100 - cat.lc) / SCALE).map(lambda x: f"{x:.4f}")
    cat = cat.drop(columns="lc")

    week = (traffic.fiscal_year.astype(int) * 100 + traffic.fiscal_week.astype(int)).to_numpy()
    g = pd.DataFrame(lc).groupby([traffic.store_id.to_numpy(), week]).sum().stack().rename("lc").reset_index()
    g.columns = ["store_id", "fiscal_week_id", "item_idx", "lc"]
    g["product_id"] = it.product_id.to_numpy()[g.item_idx]
    g["fiscal_year"], g["fiscal_week"] = g.fiscal_week_id // 100, g.fiscal_week_id % 100
    iw = published["fact_sales_item_week"].merge(g[["store_id", "product_id", "fiscal_year", "fiscal_week", "lc"]],
                                                 on=["store_id", "product_id", "fiscal_year", "fiscal_week"],
                                                 how="left", validate="one_to_one")
    iw["landed_cost_of_units_sold"] = (iw.lc / SCALE).map(lambda x: f"{x:.4f}")
    iw = iw.drop(columns="lc")
    return {**published, "fact_sales_category_day": cat, "fact_sales_item_week": iw}


def store_opening_receipts(ctx: Context, ledger: dict, tables: dict) -> pd.DataFrame:
    """IN-08: each new store's one-time opening receipt, recorded by store for opening economics.

    The core ledger stays company-wide: the cover target counts each trading store's stock once, rising by
    one store's stock in the month before it opens. Stores already trading at the start of the history are
    in the opening stock (IN-17) and have no opening receipt here, so no store is counted twice."""
    months = ctx.months.set_index("key")
    first_end = months.loc[ctx.month_of_day[0], "end"]
    wac = ledger["wac"]
    rows = []
    for _, s in tables["dim_store"].sort_values("store_id").iterrows():
        open_d = date.fromisoformat(str(s.open_date))
        if open_d <= first_end:
            continue
        key_open = months.index[(months.start <= open_d) & (months.end >= open_d)][0]
        receipt_key = months.index[months.index.get_loc(key_open) - 1]
        if receipt_key not in wac:
            continue                                       # receipt month after the history
        units = ctx.store_stock
        rows.append({"store_id": s.store_id, "open_date": open_d, "receipt_fiscal_year": receipt_key // 100,
                     "receipt_fiscal_month": receipt_key % 100, "units": float(units.sum()),
                     "value_at_average_cost": float((units * wac[receipt_key]).sum() / SCALE)})
    return pd.DataFrame(rows)
