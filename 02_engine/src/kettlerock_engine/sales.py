"""Milestone 4: items, category sales and item sales, built on Milestone 3's traffic.

The integer chain, in order:

1. Expected units per bucket = transactions x items per transaction x the bucket's within-month
   share. Buckets are consumables, general merchandise, and each seasonal window at full price
   and in clearance. A seasonal sell-through miss lowers its window's expected units here.
2. Daily items = Poisson draw around the sum of the buckets' expected units (the store total).
3. Items are allocated across buckets by a multinomial draw on expected units x category drift,
   so the buckets always sum exactly to the store total.
4. Each bucket's units are allocated across its items by a multinomial draw on item popularity.
5. Returns are drawn per unit; every amount is kept in whole cents, and the published
   category-day and item-week tables are sums of the same item-day cents.

Seasonality is applied once, to transactions (Milestone 3). Category vectors only set
within-month shares; they never multiply total demand again.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import NormalDist
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .params import Params
from .traffic import growth_index, read_sealed
from .world import _easter
from .world import stream, seed_from_hex, SEASONAL as SEASONAL_MISS

# Rules stated in the parameter file (DS-13, DS-14, MP-09a); the tests check this text matches
PEAK_DAYS = 14                 # DS-13: final 14 calendar days of each window
PEAK_WEIGHT = 3.0              # DS-13: weight rises from 1 to 3
CLEARANCE_DEPTH = 0.50         # MP-09a
DIVERTED_SHARE = 0.50          # MP-09d: half of the units lost at full price sell in clearance
CLEARANCE_DAYS_OTHER = 7       # DS-14: Easter, summer and back-to-school

CATS = ["Consumables", "General merchandise", "Seasonal"]
WINDOW_NAMES = ["Easter and spring", "Summer", "Back-to-school", "Halloween", "Christmas"]
WORLD_WINDOW_NAMES = {"Easter": "Easter and spring"}      # the sealed event log's short name


# ---------------------------------------------------------------- seasonal windows (DS-07 to DS-14)

@dataclass
class Window:
    name: str
    year: int
    start: date
    end: date
    clr_start: date
    clr_end: date

    @property
    def key(self):
        return f"{self.name}|{self.year}"

    def profile(self, d: np.ndarray) -> np.ndarray:
        """DS-13: weight 1 on the first day, rising in a straight line to 3 on the first of the final 14 days."""
        peak = self.end - timedelta(days=PEAK_DAYS - 1)
        span = max((peak - self.start).days, 1)
        x = np.array([(di - self.start).days for di in d], dtype=float) / span
        return 1 + (PEAK_WEIGHT - 1) * np.clip(x, 0, 1)


def seasonal_windows(years) -> list[Window]:
    out = []
    for y in years:
        e = _easter(y)
        wins = [("Easter and spring", e - timedelta(weeks=6), e + timedelta(days=1)),
                ("Summer", date(y, 5, 15), date(y, 8, 15)),
                ("Back-to-school", date(y, 7, 15), date(y, 9, 15)),
                ("Halloween", date(y, 8, 15), date(y, 10, 31))]
        for n, s, t in wins:
            out.append(Window(n, y, s, t, t + timedelta(days=1), t + timedelta(days=CLEARANCE_DAYS_OTHER)))
        out.append(Window("Christmas", y, date(y, 11, 1), date(y, 12, 24), date(y, 12, 26), date(y + 1, 1, 15)))
    for w in out:                                 # Halloween clearance is the first week of November
        if w.name == "Halloween":
            w.clr_start, w.clr_end = date(w.year, 11, 1), date(w.year, 11, 7)
    return out


# ---------------------------------------------------------------- items and popularity (VAR-08)

def item_table(params: Params, dim_product: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Items with price in cents, clearance price, bucket group and popularity (lognormal, VAR-08)."""
    p = dim_product.sort_values("product_id").reset_index(drop=True).copy()
    p["price_cents"] = (p.price_point.astype(float) * 100).round().astype(int)
    p["clearance_cents"] = np.floor(p.price_cents * (1 - CLEARANCE_DEPTH) + 0.5).astype(int)   # half up
    p["group"] = np.where(p.category == "Seasonal", p.seasonal_window, p.category)
    # VAR-08: evenly spaced points of a lognormal distribution within each bucket group; the seed
    # decides only which item receives which weight, so concentration is the same for every seed
    sigma = params.value("VAR-08")
    rng = stream(seed, "item_popularity")
    w = np.zeros(len(p))
    for g in sorted(p.group.unique()):
        idx = np.where(p.group.to_numpy() == g)[0]
        n = len(idx)
        z = np.array([NormalDist().inv_cdf((k + 0.5) / n) for k in range(n)])
        w[idx] = np.exp(sigma * z)[rng.permutation(n)]
    p["popularity"] = w / pd.Series(w).groupby(p.group).transform("sum").to_numpy()
    return p


# ---------------------------------------------------------------- bucket shares and calibration

@dataclass
class Calibration:
    """Derived quantities, computed from public parameters, the item draw and the base calendar."""
    unit_weight: dict                 # a_c for consumables and general merchandise, b_w per window name
    clearance_k: dict                 # clearance intensity per window instance
    clearance_share: float            # MP-09b
    units_per_transaction: float      # U (TK-01)
    report: dict = field(default_factory=dict)


def _month_vec(params: Params, pid: str) -> dict:
    return {int(k): v for k, v in params.vector(pid).items()}


def bucket_weights(dates: np.ndarray, windows: list[Window], cal: Calibration, cons_m: dict, gm_m: dict) -> pd.DataFrame:
    """Unnormalised within-day weights for every bucket; shares are these divided by their row sum."""
    months = np.array([d.month for d in dates])
    cols = {"Consumables": cal.unit_weight["Consumables"] * np.vectorize(cons_m.get)(months),
            "General merchandise": cal.unit_weight["General merchandise"] * np.vectorize(gm_m.get)(months)}
    for w in windows:
        full = (dates >= w.start) & (dates <= w.end)
        clr = (dates >= w.clr_start) & (dates <= w.clr_end)
        if full.any():
            col = np.zeros(len(dates)); col[full] = cal.unit_weight[w.name] * w.profile(dates[full])
            cols[f"{w.key}|full"] = col
        if clr.any():
            col = np.zeros(len(dates)); col[clr] = cal.clearance_k.get(w.key, 0.0)
            cols[f"{w.key}|clear"] = col
    return pd.DataFrame(cols, index=dates)


def calibrate(params: Params, items: pd.DataFrame, windows: list[Window], company_traffic: pd.Series,
              fy2026: tuple[date, date], iterations: int = 200) -> Calibration:
    """Solve the derived quantities on the FY2026 base world (no events, no noise).

    Unit weights give net-sales shares of 45/40/15 (MP-02 to MP-04) and window volumes in
    proportion to item counts (DS-15); the clearance share gives company markdowns near
    1.5% of gross sales (MP-09, validated); U gives a net ticket of $11.50 (TK-01)."""
    disc, ret = params.value("MP-10") / 100, params.value("MP-11") / 100
    target_share = {c: params.value(p) / 100 for c, p in zip(CATS, ["MP-02", "MP-03", "MP-04"])}
    target_md = params.value("MP-09") / 100
    n_items = items.groupby("group").size()
    avg_price = (items.popularity * items.price_cents).groupby(items.group).sum() / 100
    avg_clear = (items.popularity * items.clearance_cents).groupby(items.group).sum() / 100
    dates = np.array(company_traffic.index)
    t = company_traffic.to_numpy()
    in_fy = (dates >= fy2026[0]) & (dates <= fy2026[1])
    cons_m, gm_m = _month_vec(params, "DS-05"), _month_vec(params, "DS-06")

    cal = Calibration({"Consumables": 1.0, "General merchandise": 1.0, **{n: 0.1 for n in WINDOW_NAMES}},
                      {w.key: 0.05 for w in windows}, 0.2, 1.0)
    for _ in range(iterations):
        W = bucket_weights(dates, windows, cal, cons_m, gm_m)
        units = W.div(W.sum(axis=1), axis=0).mul(t, axis=0)            # expected units, per unit of U
        # clearance intensity per instance: clearance units = share / (1 - share) x the instance's full units
        for w in windows:
            fc, cc = f"{w.key}|full", f"{w.key}|clear"
            if fc in units and cc in units and units[cc].sum() > 0:
                want = cal.clearance_share / (1 - cal.clearance_share) * units[fc].sum()
                cal.clearance_k[w.key] *= want / units[cc].sum()
        u = units[in_fy].sum()
        sales, md, gross = {}, 0.0, 0.0
        win_units = {n: 0.0 for n in WINDOW_NAMES}
        for col, n_u in u.items():
            if col in ("Consumables", "General merchandise"):
                g = n_u * avg_price[col]; gross += g
                sales[col] = sales.get(col, 0) + g * (1 - disc) * (1 - ret)
            else:
                name, _, kind = col.split("|")
                win_units[name] += n_u
                if kind == "full":
                    g = n_u * avg_price[name]; gross += g
                    sales["Seasonal"] = sales.get("Seasonal", 0) + g * (1 - disc) * (1 - ret)
                else:
                    g = n_u * avg_price[name]; gross += g; md += n_u * (avg_price[name] - avg_clear[name])
                    sales["Seasonal"] = sales.get("Seasonal", 0) + n_u * avg_clear[name] * (1 - ret)
        total = sum(sales.values())
        for c in ("Consumables", "General merchandise"):
            cal.unit_weight[c] *= (target_share[c] / (sales[c] / total)) ** 0.7
        seas_scale = (target_share["Seasonal"] / (sales["Seasonal"] / total)) ** 0.7
        tot_w = sum(win_units.values())
        for n in WINDOW_NAMES:
            want = n_items[n] / n_items[WINDOW_NAMES].sum()
            cal.unit_weight[n] *= seas_scale * (want / (win_units[n] / tot_w)) ** 0.7
        logit = np.log(cal.clearance_share / (1 - cal.clearance_share)) + 0.5 * np.log(target_md / (md / gross))
        cal.clearance_share = float(np.clip(1 / (1 + np.exp(-logit)), 0.01, 0.6))
    cal.units_per_transaction = params.value("SE-06") / (total / u.sum())
    cal.report = {"net_sales_share": {c: sales[c] / total for c in sales}, "markdown_rate": md / gross,
                  "window_share_of_seasonal_units": {n: win_units[n] / tot_w for n in WINDOW_NAMES},
                  "net_sales_per_unit": total / u.sum(), "clearance_share": cal.clearance_share,
                  "units_per_transaction": cal.units_per_transaction}
    return cal


# ---------------------------------------------------------------- the daily generation

def expected_buckets(traffic: pd.DataFrame, cal: Calibration, windows, params: Params, tables: dict,
                     sealed) -> tuple[pd.DataFrame, pd.DataFrame, np.ndarray]:
    """Expected units per store-day and bucket, with the seasonal miss applied. Also returns the
    internal seasonal records Milestone 5 needs and the items-per-transaction path."""
    dates = traffic.date.to_numpy()
    uniq = np.array(sorted(set(dates)))
    W = bucket_weights(uniq, windows, cal, _month_vec(params, "DS-05"), _month_vec(params, "DS-06"))
    S = W.div(W.sum(axis=1), axis=0)
    g_tkt = growth_index(tables["dim_date"], sealed.comp_tkt)
    upt = cal.units_per_transaction * pd.Series(uniq).map(g_tkt).to_numpy()
    per_day = S.mul(upt, axis=0)                                   # expected units per transaction, by bucket
    idx = pd.Index(uniq).get_indexer(dates)
    E = pd.DataFrame(per_day.to_numpy()[idx] * traffic.transactions.to_numpy()[:, None], columns=S.columns)
    base_trx = traffic.expected.to_numpy()                          # for calendar-adjusted checks
    E0 = pd.DataFrame(per_day.to_numpy()[idx] * base_trx[:, None], columns=S.columns)

    # MP-09d: a seasonal sell-through miss lowers its window's full-price units; half of the lost units
    # sell in clearance instead and the rest become unsold stock (kept for Milestone 5)
    seasonal = []
    miss = sealed.events[sealed.events.type == SEASONAL_MISS]
    for _, e in miss.iterrows():
        start = pd.Timestamp(e.window_start).date()
        name = WORLD_WINDOW_NAMES.get(e.window, e.window)
        w = next(x for x in windows if x.name == name and x.start == start)
        fc, cc = f"{w.key}|full", f"{w.key}|clear"
        sf = float(e.unit_shortfall_pct) / 100
        for frame in (E, E0):
            lost = frame[fc] * sf
            per_store = pd.Series(lost.to_numpy()).groupby(traffic.store_id.to_numpy()).sum()
            clr_tot = pd.Series(frame[cc].to_numpy()).groupby(traffic.store_id.to_numpy()).sum() if cc in frame else None
            if frame is E:
                seasonal.append(pd.DataFrame({"store_id": traffic.store_id, "date": traffic.date, "window": w.key,
                                              "full_price_demand_before_miss": frame[fc].to_numpy(),
                                              "lost_full_price_units": lost.to_numpy()}))
            frame[fc] = frame[fc] - lost
            if cc in frame:
                add = (DIVERTED_SHARE * per_store / clr_tot.replace(0, np.nan)).fillna(0)
                frame[cc] = frame[cc] * (1 + traffic.store_id.map(add).to_numpy())
    internal = pd.concat(seasonal, ignore_index=True) if seasonal else pd.DataFrame()
    if len(internal):
        internal = internal[internal.full_price_demand_before_miss > 0]
        internal["diverted_to_clearance"] = DIVERTED_SHARE * internal.lost_full_price_units
        internal["unsold_units"] = internal.lost_full_price_units - internal.diverted_to_clearance
    return E, E0, internal


def category_drift(traffic: pd.DataFrame, seed: int, sd: float, phi: float) -> np.ndarray:
    """TR-10, TR-11: weekly AR(1) drift per store-category on the log share weight."""
    week = (traffic.fiscal_year.astype(int) * 100 + traffic.fiscal_week.astype(int)).to_numpy()
    rng = stream(seed, "category_drift")
    innov = sd * np.sqrt(1 - phi ** 2)
    out = np.ones((len(traffic), len(CATS)))
    stores = traffic.store_id.to_numpy()
    for store in sorted(set(stores)):
        rows = np.where(stores == store)[0]
        weeks = sorted(set(week[rows]))
        for c in range(len(CATS)):
            x, vals = rng.normal(0, sd), {}
            for k, wk in enumerate(weeks):
                if k:
                    x = phi * x + rng.normal(0, innov)
                vals[wk] = np.exp(x - sd ** 2 / 2)
            out[rows, c] = [vals[w] for w in week[rows]]
    return out


def bucket_category(col: str) -> int:
    return CATS.index(col) if col in CATS[:2] else 2


def draw_bucket_units(traffic, E, seed, drift) -> tuple[np.ndarray, np.ndarray]:
    """Daily items (Poisson), then a multinomial allocation across buckets weighted by category drift."""
    lam = E.sum(axis=1).to_numpy()
    items = stream(seed, "sales_items").poisson(lam)
    cat_of = np.array([bucket_category(c) for c in E.columns])
    w = E.to_numpy() * drift[:, cat_of]
    tot = w.sum(axis=1, keepdims=True)
    p = np.divide(w, tot, out=np.zeros_like(w), where=tot > 0)
    p[tot[:, 0] == 0, 0] = 1.0                    # closed days: no items, any valid distribution
    p = p / p.sum(axis=1, keepdims=True)
    units = stream(seed, "sales_buckets").multinomial(items, p)
    return items, units


def generate_sales(cfg, params: Params, tables: dict, traffic: pd.DataFrame, seed_hex: str, sealed_bytes: bytes,
                   cal: Calibration | None = None, items_df: pd.DataFrame | None = None) -> dict:
    """Run the chain and return item-day arrays in cents plus everything the published tables need."""
    seed = seed_from_hex(seed_hex)
    sealed = read_sealed(sealed_bytes)
    items_df = items_df if items_df is not None else item_table(params, tables["dim_product"], seed)
    years = sorted({d.year for d in traffic.date})
    windows = seasonal_windows(range(years[0] - 1, years[-1] + 1))
    if cal is None:
        cal = calibrate_from_traffic(params, items_df, windows, traffic, tables)
    E, E0, internal = expected_buckets(traffic, cal, windows, params, tables, sealed)
    drift = category_drift(traffic, seed, params.value("TR-10"), params.value("TR-11"))
    items, units = draw_bucket_units(traffic, E, seed, drift)

    n, n_items = len(traffic), len(items_df)
    full = np.zeros((n, n_items), dtype=np.int32)
    clear = np.zeros((n, n_items), dtype=np.int32)
    rng = stream(seed, "sales_items_alloc")
    for j, col in enumerate(E.columns):
        group = col if col in CATS[:2] else col.split("|")[0]
        members = np.where(items_df.group.to_numpy() == group)[0]
        pv = items_df.popularity.to_numpy()[members]
        rows = np.where(units[:, j] > 0)[0]
        if not len(rows):
            continue
        alloc = rng.multinomial(units[rows, j], pv / pv.sum())
        target = clear if col.endswith("|clear") else full
        target[np.ix_(rows, members)] += alloc
    r = params.value("MP-11") / 100
    rr = stream(seed, "sales_returns")
    ret_full, ret_clear = rr.binomial(full, r).astype(np.int32), rr.binomial(clear, r).astype(np.int32)
    price = items_df.price_cents.to_numpy(dtype=np.int32)[None, :]
    cprice = items_df.clearance_cents.to_numpy(dtype=np.int32)[None, :]
    gross = (full + clear) * price
    markdown = clear * (price - cprice)
    discount = np.floor(full * price * params.value("MP-10") / 100 + 0.5).astype(np.int32)
    returns = ret_full * price + ret_clear * cprice
    return {"items": items, "units_sold": full + clear, "units_returned": ret_full + ret_clear,
            "gross": gross, "discount": discount, "markdown": markdown, "returns": returns,
            "clearance_units": clear, "expected_by_bucket": E, "expected_base_by_bucket": E0,
            "seasonal_internal": internal, "calibration": cal, "items_table": items_df, "windows": windows}


def calibrate_from_traffic(params, items_df, windows, traffic, tables) -> Calibration:
    dd = tables["dim_date"].assign(d=pd.to_datetime(tables["dim_date"].date).dt.date)
    fy = dd[dd.fiscal_year == 2026].d
    base = traffic.expected / traffic.event_mult.replace(0, np.nan)
    company = base.fillna(0).groupby(traffic.date.to_numpy()).sum().sort_index()
    return calibrate(params, items_df, windows, company, (fy.min(), fy.max()))


# ---------------------------------------------------------------- published tables

def publish(traffic: pd.DataFrame, s: dict, tables: dict) -> dict:
    it = s["items_table"]
    cat_codes = pd.Categorical(it.category, categories=CATS).codes
    keys = traffic[["date_id", "date", "store_id"]].reset_index(drop=True)

    def by_category(a):
        return np.stack([a[:, cat_codes == c].sum(axis=1) for c in range(len(CATS))], axis=1)

    blocks = {k: by_category(s[k].astype(np.int64)) for k in ("units_sold", "units_returned", "gross", "discount", "markdown", "returns")}
    rows = []
    for c, name in enumerate(CATS):
        d = keys.copy()
        d["category_id"] = it[it.category == name].category_id.iloc[0]
        d["category"] = name
        for k, v in blocks.items():
            d[k] = v[:, c]
        rows.append(d)
    cat = pd.concat(rows, ignore_index=True)
    cat = _money(cat)

    week = (traffic.fiscal_year.astype(int) * 100 + traffic.fiscal_week.astype(int)).to_numpy()
    avail = _availability(traffic, s)
    frames = []
    for k in ("units_sold", "units_returned", "gross", "discount", "markdown", "returns"):
        frames.append(pd.DataFrame(s[k]).groupby([traffic.store_id.to_numpy(), week]).sum().stack().rename(k))
    iw = pd.concat(frames, axis=1)
    iw.index.names = ["store_id", "fiscal_week_id", "item_idx"]
    iw = iw.reset_index()
    a = avail.groupby([traffic.store_id.to_numpy(), week]).max().stack().rename("available").reset_index()
    a.columns = ["store_id", "fiscal_week_id", "item_idx", "available"]
    iw = iw.merge(a, on=["store_id", "fiscal_week_id", "item_idx"])
    iw = iw[iw.available].drop(columns="available")
    iw["product_id"] = it.product_id.to_numpy()[iw.item_idx]
    iw["fiscal_year"] = iw.fiscal_week_id // 100
    iw["fiscal_week"] = iw.fiscal_week_id % 100
    iw = _money(iw.drop(columns="item_idx"))
    iw["average_selling_price"] = np.where(iw.net_units > 0, (iw.net_sales / iw.net_units.where(iw.net_units > 0)).round(4), np.nan)
    iw = iw[["store_id", "product_id", "fiscal_year", "fiscal_week", "units_sold", "units_returned", "net_units",
             "gross_sales", "discounts", "markdowns", "returns_value", "net_sales", "average_selling_price"]]
    iw = iw.sort_values(["store_id", "product_id", "fiscal_year", "fiscal_week"]).reset_index(drop=True)

    tr = traffic[["date_id", "date", "store_id", "status", "transactions"]].rename(columns={"status": "trading_status"}).copy()
    tr["items"] = s["items"].astype(np.int64)
    tr = tr.sort_values(["store_id", "date_id"]).reset_index(drop=True)
    cat = cat[["date_id", "date", "store_id", "category_id", "category", "units_sold", "units_returned", "net_units",
               "gross_sales", "discounts", "markdowns", "returns_value", "net_sales"]]
    cat = cat.sort_values(["store_id", "date_id", "category_id"]).reset_index(drop=True)
    return {"fact_traffic_day": tr, "fact_sales_category_day": cat, "fact_sales_item_week": iw}


def _money(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    d["net_units"] = d.units_sold - d.units_returned
    net = d.gross - d.discount - d.markdown - d.returns
    for k, out in [("gross", "gross_sales"), ("discount", "discounts"), ("markdown", "markdowns"), ("returns", "returns_value")]:
        d[out] = d[k] / 100
    d["net_sales"] = net / 100
    return d.drop(columns=["gross", "discount", "markdown", "returns"])


def _availability(traffic: pd.DataFrame, s: dict) -> pd.DataFrame:
    """An item is on sale on a trading day if it is non-seasonal, or the day is in its window or clearance."""
    it, wins = s["items_table"], s["windows"]
    dates = traffic.date.to_numpy()
    trading = traffic.status.isin(["open", "reduced_hours"]).to_numpy()
    on = np.zeros((len(traffic), len(it)), dtype=bool)
    on[:, (it.category != "Seasonal").to_numpy()] = True
    for w in wins:
        cols = (it.group == w.name).to_numpy()
        days = ((dates >= w.start) & (dates <= w.end)) | ((dates >= w.clr_start) & (dates <= w.clr_end))
        on[np.ix_(days, cols)] = True
    on &= trading[:, None]
    return pd.DataFrame(on)


# ---------------------------------------------------------------- category noise measure (TR-12)

def category_noise(traffic: pd.DataFrame, s: dict, events: pd.DataFrame, calendar_adjusted: bool = True) -> pd.DataFrame:
    """Weekly noise and persistence per store-category, consumables and general merchandise only.

    Calendar-adjusted: each week's final category units divided by that week's expected category units
    before store drift, category drift and sampling. Same eligible weeks as the traffic measure."""
    from .traffic import eligible_weeks, noise_stats
    it = s["items_table"]
    E0 = s["expected_base_by_bucket"]
    week = (traffic.fiscal_year.astype(int) * 100 + traffic.fiscal_week.astype(int)).to_numpy()
    frames = []
    for c in CATS[:2]:
        cols = (it.category == c).to_numpy()
        units = s["units_sold"][:, cols].sum(axis=1)
        d = pd.DataFrame({"store_id": traffic.store_id.to_numpy(), "wk": week, "units": units,
                          "exp": E0[c].to_numpy(), "category": c})
        frames.append(d.groupby(["store_id", "wk", "category"]).agg(units=("units", "sum"), exp=("exp", "sum"),
                                                                   days=("units", "size")).reset_index())
    wk = pd.concat(frames)
    wk = wk[wk.days == 7]
    wk["y"] = wk.units / wk.exp if calendar_adjusted else wk.units
    return noise_stats(wk, "y", ["store_id", "category"], eligible_weeks(traffic, events))
