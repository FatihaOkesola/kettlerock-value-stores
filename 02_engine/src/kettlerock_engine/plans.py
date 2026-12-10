"""Milestone 7: plan versions.

Builds the five generated plan versions (spec sections 9 and 10):

    BUD_FY2026      budget, as of 2025-01-15, actuals through Q3 FY2025 plus a Q4 estimate
    LRP_2025        long-range plan FY2026-FY2030, as of 2025-03-31, actuals through FY2025
    BUD_FY2027      budget, as of 2026-01-15, actuals through Q3 FY2026 plus a Q4 estimate
    FCST_FY2027_Q1  forecast 3 + 9, as of 2026-05-15
    FCST_FY2027_Q2  forecast 6 + 6, as of 2026-08-15

Information firewall: every version is built by `build_version`, which receives one frozen `Snapshot` and the
parameter file, nothing else. The snapshot holds only the published actual tables cut at the version's
actuals-through date, cost-history rows in effect on the as-of date, the stores and remodels committed by the
as-of date (PV-01), current leases as they stood on the as-of date, and macro data published by the as-of date
(PV-07 to PV-10). Sealed values, the events log and engine internals never enter it.

Amounts are whole $0.0001 (SCALE) in the published tables, so each plan's P&L, cash flow and balance sheet tie
exactly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .finance import SCALE, STORE_YEAR_DAYS, PRIME_SPREAD_OVER_OVERNIGHT, covenant_in_force, to_v, fmt
from .params import Params
from .traffic import PROVINCE_NAME, ramp_factor, _month_index, REMODEL_CLOSED_DAYS

GENERATED = ["BUD_FY2026", "LRP_2025", "BUD_FY2027", "FCST_FY2027_Q1", "FCST_FY2027_Q2"]
PLAN_YEARS = {"BUD_FY2026": [2026], "LRP_2025": [2026, 2027, 2028, 2029, 2030], "BUD_FY2027": [2027],
              "FCST_FY2027_Q1": [2027], "FCST_FY2027_Q2": [2027]}
BUDGET_OF = {"FCST_FY2027_Q1": "BUD_FY2027", "FCST_FY2027_Q2": "BUD_FY2027"}

COMMIT_MONTHS = 12            # PV-01
MIN_COMP_QUARTERS = 2         # PV-02
CPI_PUBLICATION_DAYS = 21     # PV-09: a month's CPI is visible 21 days after the month ends
CPI_BEYOND_HORIZON = 2.0      # PV-09
WAGE_KNOWN_MONTHS = 6         # PV-10
REMODEL_REOPEN_DAYS = 30      # PV-06
MATURE_YEARS = 3.0            # PV-02: the public ramp curve reaches 1.00 at three years
CATS = {"CAT-CON": "Consumables", "CAT-GM": "General merchandise", "CAT-SEA": "Seasonal"}
GEOS = ["Canada", "Ontario", "Quebec", "Nova Scotia", "New Brunswick"]


def _num(s) -> np.ndarray:
    return pd.to_numeric(s, errors="coerce").fillna(0).to_numpy(dtype=float)


def _d(x) -> date:
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


# ======================================================================== calendar helpers

def fiscal_months(dim_date: pd.DataFrame) -> pd.DataFrame:
    d = dim_date.assign(d=pd.to_datetime(dim_date.date).dt.date)
    g = d.groupby(["fiscal_year", "fiscal_month"]).agg(start=("d", "min"), end=("d", "max"), days=("d", "size")).reset_index()
    g["key"] = g.fiscal_year * 100 + g.fiscal_month
    return g.sort_values("key").reset_index(drop=True)


def month_of(months: pd.DataFrame, d: date) -> int:
    hit = months[(months.start <= d) & (months.end >= d)]
    return int(hit.key.iat[0])


def commitment_date(months: pd.DataFrame, open_d: date) -> date:
    """PV-01: an opening (or a remodel) is committed 12 months before the first day of its fiscal month."""
    hit = months[(months.start <= open_d) & (months.end >= open_d)]
    if hit.empty:                                    # before the calendar: long committed
        return open_d - timedelta(days=366 * COMMIT_MONTHS // 12)
    start = hit.start.iat[0]
    return (pd.Timestamp(start) - pd.DateOffset(months=COMMIT_MONTHS)).date()


# ======================================================================== the snapshot (firewall)

@dataclass
class Snapshot:
    scenario_id: str
    as_of: date
    actuals_through: date
    last_actual_key: int
    months: pd.DataFrame
    dim_date: pd.DataFrame
    dim_holiday: pd.DataFrame
    dim_product: pd.DataFrame
    stores: pd.DataFrame                  # committed stores, current leases as of the as-of date
    cost_history: pd.DataFrame            # rows in effect on the as-of date
    traffic: pd.DataFrame                 # actual store-days through actuals_through
    category_day: pd.DataFrame
    item_week: pd.DataFrame
    inventory_month: pd.DataFrame
    pnl_month: pd.DataFrame
    store_cost_month: pd.DataFrame
    cash_debt: pd.DataFrame
    capex_month: pd.DataFrame
    macro: dict = field(default_factory=dict)


def make_snapshot(scenario_id: str, published: dict, cfg) -> Snapshot:
    """Freeze everything a version may see. Nothing dated after the cut-offs survives."""
    sc = published["dim_scenario"].set_index("scenario_id").loc[scenario_id]
    as_of, thru = _d(sc.as_of_date), _d(sc.actuals_through)
    months = fiscal_months(published["dim_date"])
    last_key = month_of(months, thru)
    dd = published["dim_date"].assign(d=pd.to_datetime(published["dim_date"].date).dt.date)

    st = published["dim_store"].copy()
    st["open_d"] = st.open_date.map(_d)
    st["commit_d"] = st.open_d.map(lambda x: commitment_date(months, x))
    st = st[(st.open_d <= thru) | (st.commit_d <= as_of)].copy()
    # leases as they stood on the as-of date: a renewal dated after it is the end of the current lease
    st["lease_start"] = st.lease_term_start.map(_d)
    st["lease_end"] = st.lease_term_end.map(_d)
    renewed_later = st.lease_start > as_of
    st["current_lease_end"] = np.where(renewed_later, st.lease_start, st.lease_end)
    st["renewals_at_as_of"] = st.lease_renewals_taken.astype(int) - renewed_later.astype(int)
    st["current_lease_start"] = [
        (s.open_d if r <= 0 else _add_years(e, -5 if r >= 1 else -10)) if rl else s.lease_start
        for s, r, e, rl in zip(st.itertuples(), st.renewals_at_as_of, st.current_lease_end, renewed_later)]
    # the occupancy cost known on the as-of date: the published actual for trading stores, the signed lease
    # for committed stores not yet trading; never the renewed rent of a renewal after the as-of date
    sc_cost = published["fact_store_cost_month"]
    occ = sc_cost[(sc_cost.account_id == "6100")].assign(key=lambda d: d.fiscal_year * 100 + d.fiscal_month)
    occ = occ[occ.key <= last_key]
    last_occ = occ.sort_values("key").groupby("store_id").tail(1).set_index("store_id")
    days_in = months.set_index("key").days
    current_annual = {}
    for s in st.itertuples():
        if s.store_id in last_occ.index and s.open_d <= months.set_index("key").start[last_key]:
            r = last_occ.loc[s.store_id]
            current_annual[s.store_id] = float(r.amount) / days_in[r.key] * STORE_YEAR_DAYS
        else:
            current_annual[s.store_id] = float(s.annual_occupancy_cost)
    st["annual_occupancy_now"] = st.store_id.map(current_annual)
    # remodels: one at each lease renewal, reopening PV-06 days later (CAP-11); visible once committed (PV-01)
    st = st.drop(columns=["remodel_reopen_date"])

    ch = published["fact_cost_history"]
    ch = ch[ch.effective_date.map(_d) <= as_of].copy()

    def upto_date(df):
        df = df.assign(date=df.date.map(lambda x: _d(x).isoformat()))      # one date type, whatever the source
        return df[df.date.map(_d) <= thru].copy()

    def upto_key(df):
        k = df.fiscal_year.astype(int) * 100 + df.fiscal_month.astype(int)
        return df[(k <= last_key) & (df.scenario_id == "ACT")].copy()

    weeks = dd.groupby(["fiscal_year", "fiscal_week"]).d.max().rename("week_end").reset_index()
    iw = published["fact_sales_item_week"].merge(weeks, on=["fiscal_year", "fiscal_week"])
    iw = iw[iw.week_end <= thru].copy()
    cd = published["fact_cash_debt_month"]
    cdk = cd.fiscal_year.astype(int) * 100 + cd.fiscal_month.astype(int)
    cd = cd[(cdk <= last_key) & (cd.scenario_id == "ACT")].copy()
    snap = Snapshot(scenario_id, as_of, thru, last_key, months, published["dim_date"], published["dim_holiday"],
                    published["dim_product"], st.reset_index(drop=True), ch, upto_date(published["fact_traffic_day"]),
                    upto_date(published["fact_sales_category_day"]), iw, upto_key(published["fact_inventory_month"]),
                    upto_key(published["fact_pnl_month"]), upto_key(published["fact_store_cost_month"]), cd,
                    upto_key(published["fact_capex_month"]))
    snap.macro = macro_snapshot(cfg.calibration_sources, as_of)
    return snap


def _add_years(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:
        return d.replace(year=d.year + n, day=28)


# ======================================================================== macro outlook (PV-07 to PV-10)

def macro_snapshot(sources, as_of: date) -> dict:
    """Observed macro data published by the as-of date, and the latest Bank of Canada report then available."""
    cpi = pd.read_csv(sources / "cpi_allitems_2014_2026.csv")
    cpi["m"] = pd.PeriodIndex(cpi.ref_date, freq="M")
    visible = cpi.m.map(lambda p: p.to_timestamp(how="end").date() + timedelta(days=CPI_PUBLICATION_DAYS) <= as_of)
    cpi = cpi[visible]
    fx = pd.read_csv(sources / "usdcad_monthly_2024_2026.csv")
    fx["m"] = pd.PeriodIndex(fx.iloc[:, 0], freq="M")
    fx = fx[fx.m.map(lambda p: p.to_timestamp(how="end").date() < as_of)]
    on = pd.read_csv(sources / "overnight_target_daily_2024_2026.csv")
    on["d"] = pd.to_datetime(on.date).dt.date
    on = on[(on.d <= as_of)].dropna(subset=["overnight_target_pct"])
    mw = pd.read_csv(sources / "minimum_wage_2022_2026.csv")
    mw["d"] = pd.to_datetime(mw.effective_date).dt.date
    mpr = pd.read_csv(sources / "boc_mpr_cpi_projections.csv")
    mpr["rd"] = pd.to_datetime(mpr.report_date).dt.date
    latest = mpr[mpr.rd <= as_of].rd.max()
    return {"cpi": {g: s.set_index("m").value_2002_100.astype(float) for g, s in cpi.groupby("geo")},
            "usdcad": float(fx.sort_values("m").iloc[-1, 1]), "usdcad_month": str(fx.m.max()),
            "overnight": float(on.sort_values("d").overnight_target_pct.iloc[-1]),
            "min_wage": mw[mw.d <= _add_months(as_of, WAGE_KNOWN_MONTHS)].copy(),
            "mpr": mpr[mpr.rd == latest].copy(), "mpr_date": latest}


def _add_months(d: date, n: int) -> date:
    return (pd.Timestamp(d) + pd.DateOffset(months=n)).date()


def cpi_path(macro: dict, last: pd.Period) -> dict:
    """PV-09: monthly CPI levels by geography from the last visible observation to `last`.

    The projected year-over-year rate for each month is interpolated linearly between the last observed
    national rate and the report's quarterly anchor rates, each placed at its quarter's middle month; after the
    last anchor the rate is 2.0%, Kettlerock's authored extrapolation anchored to the Bank's 2% target. Each
    projected level = the level 12 months earlier x (1 + the rate). Provinces use the national rate."""
    obs = macro["cpi"]
    nat = obs["Canada"]
    last_obs = nat.index.max()
    anchors = [(last_obs, 100 * (nat[last_obs] / nat[last_obs - 12] - 1))]
    q = macro["mpr"][macro["mpr"].period_type == "quarter"]
    for per, v in zip(q.period, q.cpi_inflation_pct):
        mid = pd.Period(per, freq="Q").asfreq("M", how="start") + 1
        if mid > last_obs:
            anchors.append((mid, float(v)))
    anchors.sort()
    xs = np.array([(p - last_obs).n for p, _ in anchors], dtype=float)
    ys = np.array([v for _, v in anchors])
    out = {}
    for g in GEOS:
        s = obs[g].copy()
        p = last_obs + 1
        while p <= last:
            x = (p - last_obs).n
            rate = np.interp(x, xs, ys) if x <= xs[-1] else CPI_BEYOND_HORIZON
            s[p] = s[p - 12] * (1 + rate / 100)
            p += 1
        out[g] = s.sort_index()
    return out


def cpi_annual_check(macro: dict, path: dict) -> pd.DataFrame:
    """The interpolated path's calendar-year average inflation against the report's annual projections."""
    nat = path["Canada"]
    rows = []
    for _, r in macro["mpr"][macro["mpr"].period_type == "year"].iterrows():
        y = int(r.period)
        cur = [nat.get(pd.Period(f"{y}-{m:02d}", freq="M")) for m in range(1, 13)]
        prev = [nat.get(pd.Period(f"{y - 1}-{m:02d}", freq="M")) for m in range(1, 13)]
        if any(v is None for v in cur + prev):
            continue
        rows.append({"report_date": str(macro["mpr_date"]), "year": y, "reported_pct": float(r.cpi_inflation_pct),
                     "path_pct": 100 * (np.mean(cur) / np.mean(prev) - 1)})
    return pd.DataFrame(rows)


def wage_path(macro: dict, cpi: dict, provinces, days: list) -> dict:
    """PV-10: increases taking effect within six months of the as-of date are known; later ones fall on the
    province's usual anniversary date and equal projected provincial CPI inflation over the previous 12 months."""
    mw = macro["min_wage"]
    out = {}
    for code in provinces:
        name = PROVINCE_NAME[code]
        w = mw[mw.province == name].sort_values("d")
        eff, val = list(w.d), list(w.general_minimum_wage_cad.astype(float))
        while eff[-1] < days[-1]:
            nxt = _add_years(eff[-1], 1)
            p = pd.Period(nxt, freq="M") - 1
            c = cpi[name]
            val.append(round(val[-1] * c[p] / c[p - 12], 2))
            eff.append(nxt)
        idx = np.searchsorted(np.array(eff), np.array(days), side="right") - 1
        out[code] = pd.Series(np.array(val)[idx], index=days)
    return out


# ======================================================================== store-months from the snapshot

def actual_store_months(snap: Snapshot) -> pd.DataFrame:
    """Per store and fiscal month: transactions, net sales, and open, reduced, holiday-closed and other-closed days."""
    dd = snap.dim_date[["date", "fiscal_year", "fiscal_month", "fiscal_day_of_year"]]
    t = snap.traffic.merge(dd, on="date")
    t["key"] = t.fiscal_year * 100 + t.fiscal_month
    ns = snap.category_day.groupby(["store_id", "date"]).net_sales.apply(lambda s: _num(s).sum()).rename("net_sales")
    t = t.merge(ns.reset_index(), on=["store_id", "date"], how="left").fillna({"net_sales": 0.0})
    g = t.groupby(["store_id", "key"])
    out = g.agg(trx=("transactions", "sum"), net_sales=("net_sales", "sum")).reset_index()
    for name, sts in (("open_days", ["open"]), ("reduced_days", ["reduced_hours"]), ("holiday_days", ["closed_holiday"]),
                      ("closed_days", ["closed_remodel", "closed_unplanned"])):
        c = t[t.trading_status.isin(sts)].groupby(["store_id", "key"]).size().rename(name)
        out = out.merge(c.reset_index(), on=["store_id", "key"], how="left")
    out = out.fillna(0)
    out["trx_open"] = t[t.trading_status == "open"].groupby(["store_id", "key"]).transactions.sum() \
        .reindex(pd.MultiIndex.from_frame(out[["store_id", "key"]])).fillna(0).to_numpy()
    return out


def comparable_growth(snap: Snapshot, fy: int) -> dict:
    """PV-02: calendar-adjusted comparable growth for fiscal year fy to the actuals-through date, from matched
    store-days: the same store, the same fiscal day of year in both years (the 4-5-4 calendar aligns weekdays),
    kept only where the store traded a full open day in both years and had passed three years (the end of the
    public ramp curve) on the earlier day. Transactions and ticket are measured separately."""
    dd = snap.dim_date.assign(d=pd.to_datetime(snap.dim_date.date).dt.date)[["date", "d", "fiscal_year", "fiscal_day_of_year", "fiscal_quarter"]]
    t = snap.traffic.merge(dd, on="date")
    ns = snap.category_day.groupby(["store_id", "date"]).net_sales.apply(lambda s: _num(s).sum()).rename("ns")
    t = t.merge(ns.reset_index(), on=["store_id", "date"], how="left").fillna({"ns": 0.0})
    open_d = snap.stores.set_index("store_id").open_d
    cur = t[(t.fiscal_year == fy) & (t.trading_status == "open")]
    prev = t[(t.fiscal_year == fy - 1) & (t.trading_status == "open")]
    m = cur.merge(prev, on=["store_id", "fiscal_day_of_year"], suffixes=("", "_p"))
    age = np.array([(x - open_d[s]).days for s, x in zip(m.store_id, m.d_p)]) / 365.25
    m = m[age >= MATURE_YEARS]
    quarters = 0
    if len(m):
        ends = dd[dd.fiscal_year == fy].groupby("fiscal_quarter").d.max()
        seen = set(m.fiscal_quarter)
        quarters = int(sum(1 for q, e in ends.items() if e <= snap.actuals_through and q in seen))
    if quarters == 0:
        return {"quarters": 0, "store_days": 0}
    trx = m.transactions.sum() / m.transactions_p.sum() - 1
    tk = (m.ns.sum() / m.transactions.sum()) / (m.ns_p.sum() / m.transactions_p.sum()) - 1
    return {"quarters": quarters, "store_days": len(m), "trx": float(trx), "ticket": float(tk)}


# ======================================================================== the traffic and ticket plan

def public_daily(params: Params, open_d: date, fmt_: str, days: list, closed: set) -> np.ndarray:
    """PV-12, IN-04: a store at strength 1 on the public curve: SE-07 x format x ramp x weekday x month, FY2026
    level; holidays move demand within a month without changing it (TR-02), so they are carried at month level."""
    dt = pd.to_datetime(days)
    dow = pd.Series(dt.day_name()).map({k: v * 7 for k, v in PARAMS_CACHE["dow"].items()}).to_numpy()
    season = pd.Series(dt.month).map(PARAMS_CACHE["season"]).to_numpy()
    age = np.array([(d - open_d).days for d in days], dtype=float)
    base = params.value("SE-07") * (params.value("SE-04") if fmt_ == "compact" else 1.0)
    v = np.where(age >= 0, base * ramp_factor(np.maximum(age, 0)), 0.0) * dow * season
    v[[d in closed for d in days]] = 0.0
    return v


PARAMS_CACHE: dict = {}


def _cache(params: Params):
    PARAMS_CACHE["dow"] = dict(params.vector("DS-03"))
    PARAMS_CACHE["season"] = _month_index(params)




@dataclass
class Growth:
    trx: float
    ticket: float
    source: str


# ======================================================================== remodels and the normalised base year

@dataclass
class Remodel:
    reopen: date
    lift: float
    source: str


def remodel_schedule(snap: Snapshot, params: Params, horizon_end: date) -> dict:
    """PV-06: a remodel at each lease renewal, reopening 30 days after it, closed for the 7 days before reopening.
    Remodels already reopened in the snapshot carry their observed lift (PV-04) when three full fiscal months after
    reopening are in the snapshot, otherwise the planning lift (PV-05); future remodels are visible once committed
    (PV-01) and carry the planning lift."""
    plan_lift = 1 + params.value("SE-19") / 100
    hist_start = _d(snap.traffic.date.min())
    out = {}
    sm = actual_store_months(snap)
    for s in snap.stores.itertuples():
        lst = []
        if int(s.renewals_at_as_of) >= 1:
            reopen = s.current_lease_start + timedelta(days=REMODEL_REOPEN_DAYS)
            if hist_start <= reopen <= snap.actuals_through:
                lift, src = _observed_lift(snap, sm, s.store_id, reopen, plan_lift)
                lst.append(Remodel(reopen, lift, src))
        r = s.current_lease_end
        while r <= horizon_end:
            reopen = r + timedelta(days=REMODEL_REOPEN_DAYS)
            if reopen > snap.actuals_through and commitment_date(snap.months, reopen - timedelta(days=REMODEL_CLOSED_DAYS)) <= snap.as_of:
                lst.append(Remodel(reopen, plan_lift, "authored planning lift (PV-05)"))
            r = _add_years(r, 5)
        if lst:
            out[s.store_id] = lst
    return out


def _observed_lift(snap, sm, sid, reopen, plan_lift):
    keys = list(snap.months.key)
    k_close = month_of(snap.months, reopen - timedelta(days=REMODEL_CLOSED_DAYS))
    i0, i1 = keys.index(k_close), keys.index(month_of(snap.months, reopen))
    pre, post = keys[max(i0 - 3, 0):i0], keys[i1 + 1:i1 + 4]
    daily = sm.assign(d=sm.open_days + sm.reduced_days).set_index(["store_id", "key"])
    if len(pre) < 3 or len(post) < 3 or post[-1] > snap.last_actual_key or not all((sid, k) in daily.index for k in pre):
        return plan_lift, "authored planning lift (PV-05)"
    st = snap.stores.set_index("store_id")
    start = snap.months.set_index("key").start
    renewed = {x.store_id for x in snap.stores.itertuples() if int(x.renewals_at_as_of) >= 1
               and _d(snap.traffic.date.min()) <= x.current_lease_start + timedelta(days=REMODEL_REOPEN_DAYS) <= snap.actuals_through}
    others = [x for x in st.index if x not in renewed and (start[pre[0]] - st.open_d[x]).days >= MATURE_YEARS * 365.25]
    rate = lambda ids, ks: sum(daily.loc[(x, k)].trx for x in ids for k in ks if (x, k) in daily.index) / \
        max(sum(daily.loc[(x, k)].d for x in ids for k in ks if (x, k) in daily.index), 1)
    lift = (rate([sid], post) / rate([sid], pre)) / (rate(others, post) / rate(others, pre))
    return float(lift), "observed"


def availability(days: list, open_d: date, remodels: list, unplanned: set = frozenset()) -> np.ndarray:
    """Remodel factor per day: the product of the lifts of remodels already reopened, zero on remodel closure
    days and on unplanned closure days, zero before opening."""
    a = np.ones(len(days))
    for r in remodels:
        for i, d in enumerate(days):
            if d >= r.reopen:
                a[i] *= r.lift
            elif d >= r.reopen - timedelta(days=REMODEL_CLOSED_DAYS):
                a[i] = 0.0
    for i, d in enumerate(days):
        if d < open_d or d in unplanned:
            a[i] = 0.0
    return a


def base_from_actuals(snap: Snapshot, keys: list, remodels: dict) -> pd.DataFrame:
    """PV-04: actual store-months normalised to their underlying ('core') level: transactions divided by the mean
    remodel/availability factor over the month's trading days, so closures and remodel lifts are not carried
    into the plan as if they were demand. Net sales follow at the month's actual ticket."""
    dd = snap.dim_date[["date", "fiscal_year", "fiscal_month"]]
    t = snap.traffic.merge(dd, on="date")
    t["key"] = t.fiscal_year * 100 + t.fiscal_month
    t = t[t.key.isin(keys)]
    ns = snap.category_day.groupby(["store_id", "date"]).net_sales.apply(lambda s: _num(s).sum()).rename("ns")
    t = t.merge(ns.reset_index(), on=["store_id", "date"], how="left").fillna({"ns": 0.0})
    st = snap.stores.set_index("store_id")
    start = snap.months.set_index("key").start
    rows = []
    for (sid, k), g in t.groupby(["store_id", "key"]):
        trade = g[g.trading_status != "closed_holiday"]
        days = [_d(x) for x in trade.date]
        unplanned = {_d(x) for x, s_ in zip(trade.date, trade.trading_status) if s_ == "closed_unplanned"}
        a = availability(days, st.open_d[sid], remodels.get(sid, []), unplanned)
        trx = float(g.transactions.sum())
        mean_a = a.mean() if len(a) else 0.0
        core = trx / mean_a if mean_a > 0 else 0.0
        rows.append({"store_id": sid, "key": k, "core": core, "ticket": g.ns.sum() / trx if trx else np.nan,
                     "full": st.open_d[sid] <= start[k], "kind": "actual"})
    return pd.DataFrame(rows)


def project(snap: Snapshot, params: Params, base: pd.DataFrame, target_keys: list, g: Growth, remodels: dict,
            stores: pd.DataFrame, curve_years_from: int = 2026) -> pd.DataFrame:
    """PV-04 and PV-12: store-month core transactions, transactions and ticket for target_keys from the base
    frame (12 fiscal months earlier).

    A store fully trading in its base month: core = base core x (1 + comparable transactions growth) x the public
    ramp ratio between the two months' mid-month ages; ticket = base ticket x (1 + ticket growth). Any other store
    follows the public curve at strength 1 (FY2026 level, grown by the transactions growth for each later year),
    at the company base-month ticket grown by the ticket growth. Transactions = core x the mean remodel factor
    over the month's days from opening."""
    months = snap.months.set_index("key")
    keys = list(snap.months.key)
    b = base.set_index(["store_id", "key"])
    comp_ticket = base.dropna(subset=["ticket"]).assign(ns=lambda d: d.core * d.ticket).groupby("key") \
        .apply(lambda x: x.ns.sum() / x.core.sum())
    rows = []
    for k in target_keys:
        m = months.loc[k]
        bk = keys[keys.index(k) - 12]
        days = [m.start + timedelta(days=i) for i in range(int(m.days))]
        mid = m.start + timedelta(days=int(m.days) // 2)
        bm = months.loc[bk]
        bmid = bm.start + timedelta(days=int(bm.days) // 2)
        for s in stores.itertuples():
            if s.open_d > m.end:
                continue
            if (s.store_id, bk) in b.index and bool(b.loc[(s.store_id, bk)].full) and b.loc[(s.store_id, bk)].core > 0:
                r = b.loc[(s.store_id, bk)]
                ramp = ramp_factor(np.array([(mid - s.open_d).days]))[0] / ramp_factor(np.array([(bmid - s.open_d).days]))[0]
                core = r.core * (1 + g.trx) * ramp
                ticket = r.ticket * (1 + g.ticket)
                method = "base year"
            else:
                core = public_daily(params, s.open_d, s.format, days, set()).sum() * (1 + g.trx) ** (k // 100 - curve_years_from)
                ticket = comp_ticket[bk] * (1 + g.ticket)
                method = "public curve"
            a = availability(days, s.open_d, remodels.get(s.store_id, []))
            on = np.array([d >= s.open_d for d in days])
            trx = core * (a[on].sum() / max(on.sum(), 1))
            rows.append({"store_id": s.store_id, "key": k, "core": core, "trx": trx, "ticket": ticket,
                         "ns": trx * ticket, "full": s.open_d <= m.start, "method": method})
    return pd.DataFrame(rows)


def estimate_from_public_shape(snap: Snapshot, params: Params, base: pd.DataFrame, est_keys: list,
                               stores: pd.DataFrame, remodels: dict) -> pd.DataFrame:
    """PV-16: the Q4 estimate when no earlier year exists. Each store's estimate = its public-curve transactions for
    the month x the ratio of its actual core transactions to its public-curve transactions over the months observed
    so far in the year; ticket = its year-to-date ticket. No growth is assumed or observed."""
    months = snap.months.set_index("key")
    obs = base[base.kind == "actual"]
    rows = []
    for s in stores.itertuples():
        o = obs[obs.store_id == s.store_id]
        pub_obs = 0.0
        for k in o.key:
            m = months.loc[k]
            days = [m.start + timedelta(days=i) for i in range(int(m.days))]
            pub_obs += public_daily(params, s.open_d, s.format, days, set()).sum()
        strength = o.core.sum() / pub_obs if pub_obs > 0 else 1.0
        ticket = (o.core * o.ticket).sum() / o.core.sum() if o.core.sum() > 0 else \
            (obs.core * obs.ticket).sum() / obs.core.sum()
        for k in est_keys:
            m = months.loc[k]
            if s.open_d > m.end:
                continue
            days = [m.start + timedelta(days=i) for i in range(int(m.days))]
            core = public_daily(params, s.open_d, s.format, days, set()).sum() * strength
            a = availability(days, s.open_d, remodels.get(s.store_id, []))
            on = np.array([d >= s.open_d for d in days])
            trx = core * (a[on].sum() / max(on.sum(), 1))
            rows.append({"store_id": s.store_id, "key": k, "core": core, "trx": trx, "ticket": ticket,
                         "ns": trx * ticket, "full": s.open_d <= m.start, "method": "public shape x observed level"})
    return pd.DataFrame(rows)


# ======================================================================== company rates by category and month

def actual_rates(snap: Snapshot) -> pd.DataFrame:
    """Actual company figures by fiscal month and category from the snapshot."""
    dd = snap.dim_date[["date", "fiscal_year", "fiscal_month"]]
    c = snap.category_day.merge(dd, on="date")
    c["key"] = c.fiscal_year * 100 + c.fiscal_month
    for col in ("net_sales", "gross_sales", "discounts", "markdowns", "returns_value", "net_units"):
        c[col] = _num(c[col])
    a = c.groupby(["key", "category_id"])[["net_sales", "gross_sales", "discounts", "markdowns", "returns_value", "net_units"]].sum()
    i = snap.inventory_month.assign(key=lambda d: d.fiscal_year.astype(int) * 100 + d.fiscal_month.astype(int))
    for col in ("landed_cost_of_units_sold", "shrink", "write_downs", "supplier_rebates", "closing_inventory"):
        i[col] = _num(i[col])
    b = i.groupby(["key", "category_id"])[["landed_cost_of_units_sold", "shrink", "write_downs", "supplier_rebates", "closing_inventory"]].sum()
    return a.join(b, how="inner").reset_index()


RATE_COLS = ["gross_sales", "discounts", "markdowns", "returns_value", "net_units",
             "landed_cost_of_units_sold", "shrink", "write_downs", "supplier_rebates"]
COST_COLS = ["landed_cost_of_units_sold", "shrink", "write_downs", "supplier_rebates"]
# PV-03: lines driven by individual seasonal windows (a window's clearance markdowns and its end-of-season
# write-offs) are lumpy, so a forecast keeps last year's same-month rate for them rather than scaling it by the
# year-to-date ratio; a miss in one window says nothing about the next
SEASON_LINES = ("markdowns", "write_downs")


def landed_cost_index(snap: Snapshot) -> dict:
    """PV-13: by category, the cost of the trailing 52 weeks' item units at the supplier costs in effect on the
    as-of date and the FX outlook, over their actual landed cost: known cost changes enter the budget, later
    ones do not."""
    iw = snap.item_week.copy()
    last = iw.week_end.max()
    iw = iw[iw.week_end > last - timedelta(weeks=52)]
    iw["u"], iw["lc"] = _num(iw.units_sold) - _num(iw.units_returned), _num(iw.landed_cost_of_units_sold)
    g = iw.groupby("product_id")[["u", "lc"]].sum()
    ch = snap.cost_history.assign(e=lambda d: d.effective_date.map(_d)).sort_values(["product_id", "e"]).groupby("product_id").tail(1)
    ch = ch.set_index("product_id")
    fx = snap.macro["usdcad"]
    now = ch.supplier_cost.astype(float) * np.where(ch.supplier_currency == "USD", fx, 1.0) \
        * (1 + ch.inbound_freight_rate.astype(float) + ch.duty_tariff_rate.astype(float))
    cat = snap.dim_product.set_index("product_id").category_id
    g = g.join(now.rename("now")).join(cat)
    g = g[g.u > 0]
    return {c: float((x.u * x.now).sum() / x.lc.sum()) for c, x in g.groupby("category_id")}


def plan_rates(snap: Snapshot, params: Params, keys: list, mode: str, published_like: dict | None = None) -> dict:
    """Per target month: category net-sales shares, and for each category the ratio of each line to net sales.

    Budgets and the long-range plan (PV-13): each ratio from the latest actual month with the same fiscal month
    number, cost lines multiplied by the landed-cost index; where no such month exists (the FY2025 budget's
    fourth quarter), year-to-date ratios and category shares from the public plan's unit mix at year-to-date
    prices per unit. Forecasts (P5, FC-01): last year's same-month ratio x (this year's year-to-date ratio over
    last year's for the same months)."""
    act = actual_rates(snap)
    act["fm"] = act.key % 100
    lc_index = landed_cost_index(snap) if mode != "forecast" else {}
    last_fy = snap.last_actual_key // 100
    ytd = act[act.key // 100 == last_fy]
    out = {}
    fallback_shares = None
    for k in keys:
        fm = k % 100
        r = {}
        if mode == "forecast":
            ly = act[act.key == (k // 100 - 1) * 100 + fm].set_index("category_id")
            cur_ytd = ytd.groupby("category_id")[["net_sales"] + RATE_COLS].sum()
            ly_ytd = act[(act.key // 100 == last_fy - 1) & (act.fm <= snap.last_actual_key % 100)].groupby("category_id")[["net_sales"] + RATE_COLS].sum()
            shares = ly.net_sales / ly.net_sales.sum()
            for c in CATS:
                scale = {col: (cur_ytd.loc[c, col] / cur_ytd.loc[c, "net_sales"]) / (ly_ytd.loc[c, col] / ly_ytd.loc[c, "net_sales"])
                         if ly_ytd.loc[c, col] != 0 and cur_ytd.loc[c, "net_sales"] and col not in SEASON_LINES else 1.0
                         for col in RATE_COLS}
                ns_c = ly.loc[c, "net_sales"] if c in ly.index else 0.0
                r[c] = {col: (ly.loc[c, col] / ns_c * scale[col] if ns_c else 0.0) for col in RATE_COLS}
            out[k] = {"shares": shares.to_dict(), "ratios": r, "source": f"last year's {(k // 100 - 1) * 100 + fm} x YTD run-rate"}
            continue
        same = act[act.fm == fm]
        if len(same):
            src_key = same.key.max()
            src = same[same.key == src_key].set_index("category_id")
            shares = src.net_sales / src.net_sales.sum()
            source = f"actual {src_key}"
        else:
            src = ytd.groupby("category_id")[["net_sales"] + RATE_COLS].sum()
            if fallback_shares is None:
                fallback_shares = _public_shares(snap, params, ytd)
            shares = pd.Series(fallback_shares.get(k, {}))
            source = f"year-to-date FY{last_fy} ratios; public-plan category mix"
        for c in CATS:
            ns_c = src.loc[c, "net_sales"] if c in src.index else 0.0
            ratios = {col: (src.loc[c, col] / ns_c if ns_c else 0.0) for col in RATE_COLS}
            for col in COST_COLS:
                ratios[col] *= lc_index.get(c, 1.0)
            r[c] = ratios
        out[k] = {"shares": shares.to_dict(), "ratios": r, "source": source}
    out["_lc_index"] = lc_index
    return out


def _public_shares(snap: Snapshot, params: Params, ytd: pd.DataFrame) -> dict:
    """Category net-sales shares by month from the public plan's unit mix (IN-04) at year-to-date net sales per unit."""
    from .inventory import public_plan
    st = snap.stores.copy()
    st["open_date"] = st.open_d.map(lambda d: d.isoformat())
    st["remodel_reopen_date"] = ""
    start, end = snap.months.start.min(), snap.months.end.max()
    fy = snap.last_actual_key // 100
    m = snap.months[snap.months.fiscal_year.isin([fy, fy + 1])]
    plan = public_plan(params, {"dim_store": st, "dim_product": snap.dim_product, "dim_date": snap.dim_date},
                       m.start.min(), m.end.max())
    u = plan.units.copy()
    cat_units = pd.DataFrame({"CAT-CON": u["Consumables"], "CAT-GM": u["General merchandise"],
                              "CAT-SEA": u[[c for c in u.columns if c not in ("Consumables", "General merchandise")]].sum(axis=1)})
    price = ytd.groupby("category_id").apply(lambda x: x.net_sales.sum() / x.net_units.sum())
    val = cat_units * price
    val["key"] = [month_of(snap.months, d) for d in val.index]
    g = val.groupby("key").sum()
    return {k: (row / row.sum()).to_dict() for k, row in g.iterrows()}


# ======================================================================== the version

def lrp_stores(snap: Snapshot, structure_dir, params: Params) -> pd.DataFrame:
    """PV-11 and PV-12: the long-range plan's new stores, opening on the second Saturday of their fiscal month,
    standard format at SE-01 square feet, occupancy at the province's average cost per square foot of the stores
    trading on the as-of date."""
    sch = pd.read_csv(structure_dir / "lrp_2025_openings.csv")
    months = snap.months.set_index("key")
    st = snap.stores
    per_sqft = (st.annual_occupancy_now / st.selling_sq_ft.astype(float)).groupby(st.province).mean()
    rows = []
    for r in sch.itertuples():
        start = months.loc[r.fiscal_year * 100 + r.fiscal_month].start
        od = start + timedelta(days=13)
        rows.append({"store_id": r.lrp_store_id, "open_d": od, "format": r.format, "province": r.province,
                     "selling_sq_ft": float(r.selling_sq_ft), "current_lease_start": od, "current_lease_end": _add_years(od, 10),
                     "annual_occupancy_now": float(per_sqft[r.province]) * float(r.selling_sq_ft), "renewals_at_as_of": 0})
    return pd.DataFrame(rows)


def growth_for(snap: Snapshot, params: Params, target_fy: int, budget_growth: Growth | None) -> tuple[Growth, dict]:
    pub = Growth(params.value("GR-01") / 100, params.value("GR-02") / 100, "public planning rates (GR-01, GR-02)")
    sid = snap.scenario_id
    if sid.startswith("LRP"):
        return pub, {}
    obs = comparable_growth(snap, snap.last_actual_key // 100)
    if sid.startswith("BUD"):
        if obs["quarters"] >= MIN_COMP_QUARTERS:
            return Growth(obs["trx"], obs["ticket"], f"observed comparable growth, {obs['quarters']} quarters of FY{snap.last_actual_key // 100}"), obs
        return Growth(pub.trx, pub.ticket, "public-rate fallback (GR-01, GR-02): no earlier year to compare"), obs
    w = (snap.last_actual_key % 100) / 12                                  # FC-01
    g = Growth(w * obs["trx"] + (1 - w) * budget_growth.trx, w * obs["ticket"] + (1 - w) * budget_growth.ticket,
               f"FC-01 blend: {w:.2f} x year-to-date + {1 - w:.2f} x budget")
    obs["weight"] = w
    return g, obs


def build_version(snap: Snapshot, params: Params, structure_dir, budget_growth: Growth | None = None) -> dict:
    """Everything one version needs, from its snapshot only."""
    _cache(params)
    sid = snap.scenario_id
    mode = "forecast" if sid.startswith("FCST") else ("lrp" if sid.startswith("LRP") else "budget")
    months = snap.months.set_index("key")
    keys = list(snap.months.key)
    years = PLAN_YEARS[sid]
    plan_keys = [k for k in keys if k // 100 in years and k > snap.last_actual_key]
    est_keys = [k for k in keys if k > snap.last_actual_key and k < plan_keys[0]]
    model_keys = est_keys + plan_keys
    horizon_end = months.loc[plan_keys[-1]].end
    stores = snap.stores[["store_id", "open_d", "format", "province", "selling_sq_ft", "current_lease_start",
                          "current_lease_end", "annual_occupancy_now", "renewals_at_as_of"]].copy()
    stores["selling_sq_ft"] = stores.selling_sq_ft.astype(float)
    if mode == "lrp":
        stores = pd.concat([stores, lrp_stores(snap, structure_dir, params)], ignore_index=True)
    remodels = remodel_schedule(snap, params, horizon_end)
    g, obs = growth_for(snap, params, years[0], budget_growth)

    # ---------------- traffic and ticket
    fy_last = snap.last_actual_key // 100
    base_act = base_from_actuals(snap, [k for k in keys if k // 100 in (fy_last - 1, fy_last) and k <= snap.last_actual_key], remodels)
    frames = []
    if est_keys:
        if mode == "budget" and obs.get("quarters", 0) < MIN_COMP_QUARTERS:
            est = estimate_from_public_shape(snap, params, base_act[base_act.key // 100 == fy_last], est_keys, stores, remodels)
        else:
            est = project(snap, params, base_act, est_keys, Growth(obs["trx"], obs["ticket"], "observed"), remodels, stores)
        est["kind"] = "estimate"
        frames.append(est)
    base = pd.concat([base_act] + [f[["store_id", "key", "core", "ticket", "full", "kind"]] for f in frames], ignore_index=True)
    for fy in years:
        ks = [k for k in plan_keys if k // 100 == fy]
        p = project(snap, params, base, ks, g, remodels, stores)
        p["kind"] = "plan"
        frames.append(p)
        base = pd.concat([base, p[["store_id", "key", "core", "ticket", "full", "kind"]]], ignore_index=True)
    sm = pd.concat(frames, ignore_index=True)

    # ---------------- macro paths
    last_period = pd.Period(horizon_end, freq="M") + 13          # room for the next wage anniversary
    cpi = cpi_path(snap.macro, last_period)
    all_days = [months.loc[model_keys[0]].start + timedelta(days=i) for i in range((horizon_end - months.loc[model_keys[0]].start).days + 1)]
    wages = wage_path(snap.macro, cpi, sorted(stores.province.unique()), all_days)
    jan = lambda fy, geo: cpi[geo][pd.Period(f"{fy - 1}-01", freq="M")] / cpi[geo][pd.Period("2025-01", freq="M")]
    rate_pct = snap.macro["overnight"] + PRIME_SPREAD_OVER_OVERNIGHT + params.value("CAP-04")

    # ---------------- sales lines by category
    rates = plan_rates(snap, params, model_keys, "forecast" if mode == "forecast" else "budget")
    tot_ns = sm.groupby("key").ns.sum()
    comp = {}
    for k in model_keys:
        r = rates[k]
        line = {col: 0.0 for col in ["ns"] + RATE_COLS}
        mix = {}
        for c in CATS:
            nsc = tot_ns[k] * r["shares"].get(c, 0.0)
            rr = r["ratios"][c]
            for col in RATE_COLS:
                line[col] += nsc * rr[col]
            mix[c] = nsc
        line["ns"] = tot_ns[k]
        line["mix"] = mix
        comp[k] = line

    # ---------------- store costs
    hol = snap.dim_holiday.assign(d=lambda d: d.date.map(_d)).set_index(["province", "d"]).trading_status.to_dict()
    open_full = params.value("SE-10a") / 7
    store_rows = []
    smi = sm.groupby(["store_id", "key"])[["trx", "ns"]].sum()
    for s in stores.itertuples():
        rem = remodels.get(s.store_id, [])
        closed = {r.reopen - timedelta(days=i) for r in rem for i in range(1, REMODEL_CLOSED_DAYS + 1)}
        prov_cpi = cpi[PROVINCE_NAME[s.province]]
        for k in model_keys:
            m = months.loc[k]
            days = [m.start + timedelta(days=i) for i in range(int(m.days)) if m.start + timedelta(days=i) >= s.open_d]
            if not days:
                continue
            oh = np.array([0.0 if (d in closed or hol.get((s.province, d)) == "closed") else
                           open_full * (params.value("CAL-03") if hol.get((s.province, d)) == "reduced hours" else 1.0) for d in days])
            w = wages[s.province].reindex(days).to_numpy() * params.value("MAC-08")
            trx, ns = (float(smi.loc[(s.store_id, k)].trx), float(smi.loc[(s.store_id, k)].ns)) \
                if (s.store_id, k) in smi.index else (0.0, 0.0)
            fixed_h = params.value("SE-10b") * oh
            labour = (fixed_h * w).sum() + params.value("SE-10c") * trx * w.mean()
            hours = fixed_h.sum() + params.value("SE-10c") * trx
            # occupancy: the current rent until the lease ends, then stepped by provincial CPI over the expiring lease
            step = 1.0
            occ = 0.0
            for d in days:
                annual = s.annual_occupancy_now
                if d >= s.current_lease_end:
                    step = prov_cpi[pd.Period(s.current_lease_end, freq="M")] / prov_cpi[pd.Period(s.current_lease_start, freq="M")]
                    annual = annual * step
                occ += annual / STORE_YEAR_DAYS
            fixed_other = params.value("SE-23") * s.selling_sq_ft * jan(k // 100, PROVINCE_NAME[s.province]) / STORE_YEAR_DAYS * len(days)
            card = ns * params.value("SE-22") / 100
            store_rows.append({"store_id": s.store_id, "key": k, "trx": trx, "ns": ns, "hours": hours, "labour": labour,
                               "occupancy": occ, "other": card + fixed_other, "store_days": len(days)})
    sc = pd.DataFrame(store_rows)

    # ---------------- company costs, pre-opening, capital
    year_days = snap.dim_date.groupby("fiscal_year").size()
    store_days_by_key = sc.groupby("key").store_days.sum().to_dict()
    co = {}
    for k in model_keys:
        fy = k // 100
        share = months.loc[k].days / year_days[fy]
        if fy <= 2027:
            budget = params.value({2025: "CO-11a", 2026: "CO-11b", 2027: "CO-11c"}[fy])
        else:
            budget = params.value("CO-03") / 100 * sm[sm.key // 100 == fy].trx.sum() * params.value("SE-06")
        units = comp[k]["net_units"]
        if mode == "lrp":
            # PV-17: fixed head office and fixed distribution step up with the trading estate, per store-day
            sdays = store_days_by_key.get(k, 0)
            dist_fixed = params.value("CO-10c") * sdays * jan(fy, "Canada")
            head_office = params.value("CO-12b") * sdays * jan(fy, "Canada")
        else:
            dist_fixed = params.value("CO-10a") * jan(fy, "Canada") * share
            head_office = params.value("CO-12a") * jan(fy, "Canada") * share
        co[k] = {"dist": dist_fixed + params.value("CO-10b") * units,
                 "marketing": budget * share, "head_office": head_office, "net_units": units}
    capex, vintages, preopen = [], [], []
    life = {"store": int(params.value("CO-07") * 12), "it": int(params.value("CO-08") * 12)}
    for s in stores.itertuples():
        if s.open_d <= snap.actuals_through:
            k_open = 0
        else:
            k_open = month_of(snap.months, s.open_d)
        if k_open > snap.last_actual_key:
            i = keys.index(k_open)
            if keys[i - 1] in model_keys:
                preopen.append({"store_id": s.store_id, "key": keys[i - 1], "amount": params.value("SE-16")})
            half = params.value("SE-14") / 2
            for kk in (keys[i - 2], keys[i - 1]):
                if kk in model_keys:
                    capex.append({"project_id": f"NEW-{s.store_id}", "project_type": "new store", "store_id": s.store_id,
                                  "key": kk, "spend": half, "in_service_date": s.open_d})
            if k_open in model_keys:
                vintages += [("store", params.value("SE-14") - 70_000, k_open, life["store"]), ("it", 70_000, k_open, life["it"])]
        for r in remodels.get(s.store_id, []):
            if r.source == "observed" or r.reopen <= snap.actuals_through:
                continue
            k_close = month_of(snap.months, r.reopen - timedelta(days=REMODEL_CLOSED_DAYS))
            k_re = month_of(snap.months, r.reopen)
            if k_close in model_keys:
                capex.append({"project_id": f"REM-{s.store_id}-{r.reopen.year}", "project_type": "remodel", "store_id": s.store_id,
                              "key": k_close, "spend": params.value("SE-18"), "in_service_date": r.reopen})
            if k_re in model_keys:
                vintages.append(("store", params.value("SE-18"), k_re, life["store"]))
    for x in sc.itertuples():
        amt = params.value("CO-06") * x.store_days / STORE_YEAR_DAYS
        capex.append({"project_id": f"MNT-{x.store_id}", "project_type": "maintenance", "store_id": x.store_id,
                      "key": x.key, "spend": amt, "in_service_date": None})
        vintages += [("store", amt / 2, x.key, life["store"]), ("it", amt / 2, x.key, life["it"])]
    capex = pd.DataFrame(capex)
    preopen = pd.DataFrame(preopen, columns=["store_id", "key", "amount"])

    # ---------------- P&L in whole $0.0001
    act_pnl = snap.pnl_month.assign(key=lambda d: d.fiscal_year.astype(int) * 100 + d.fiscal_month.astype(int), a=lambda d: _num(d.amount))
    sign = {"4000": 1, "4100": -1, "4200": -1, "4300": -1, "5000": -1, "5100": -1, "5200": -1, "5300": 1, "6000": -1,
            "6100": -1, "6200": -1, "7000": -1, "7100": -1, "7200": -1, "8000": -1, "8100": -1, "8200": -1, "9000": -1,
            "9100": 1, "9200": -1}
    act_pnl["s"] = act_pnl.a * act_pnl.account_id.astype(str).map(sign)
    act_ebitda = act_pnl[act_pnl.account_id.astype(str) < "8000"].groupby("key").s.sum()
    act_pbt = act_pnl[act_pnl.account_id.astype(str) != "9200"].groupby("key").s.sum()
    act_tax = act_pnl[act_pnl.account_id.astype(str) == "9200"].groupby("key").a.sum()

    cd = snap.cash_debt.iloc[-1]
    V = lambda c: int(to_v(float(cd[c])))
    bal = {"cash": V("cash"), "inventory": V("inventory"), "deposits": V("supplier_deposits"), "cip": V("construction_in_progress"),
           "cost_store": V("fixed_assets_cost_store"), "cost_it": V("fixed_assets_cost_it"),
           "accum_store": V("accumulated_depreciation_store"), "accum_it": V("accumulated_depreciation_it"),
           "supplier_payables": V("supplier_payables"), "freight_payables": V("freight_duty_payables"),
           "revolver": V("revolver"), "term_loan": V("term_loan"), "equity": V("equity")}
    run_rate = V("depreciation")
    it_share = bal["cost_it"] / max(bal["cost_store"] + bal["cost_it"], 1)
    act_wc = snap.cash_debt.assign(key=lambda d: d.fiscal_year.astype(int) * 100 + d.fiscal_month.astype(int))
    act_wc = act_wc[act_wc.row_type == "month"].set_index("key")
    act_cogs = act_pnl[act_pnl.account_id.astype(str).str.startswith("5")].groupby("key").s.sum() * -1
    wc_ratio = {}
    for col in ("inventory", "supplier_deposits", "supplier_payables", "freight_duty_payables"):
        wc_ratio[col] = (act_wc[col].astype(float) / (act_cogs.reindex(act_wc.index) if col == "inventory" else act_wc.inventory.astype(float)))
    floor_cash, limit = int(to_v(params.value("CAP-08"))), int(to_v(params.value("CAP-03")))
    repay = int(to_v(params.value("CAP-01") * params.value("CAP-02") / 100 / 4))
    ebitda_hist = {k: int(to_v(v)) for k, v in act_ebitda.items()}
    tax_ytd = {}
    pbt_ytd = {}
    for k in act_pbt.index:
        pbt_ytd[k // 100] = pbt_ytd.get(k // 100, 0) + int(to_v(act_pbt[k]))
        tax_ytd[k // 100] = tax_ytd.get(k // 100, 0) + int(to_v(act_tax.get(k, 0.0)))

    pnl_rows, cash_rows, driver_rows = [], [], []
    opening_row = None
    for k in model_keys:
        fy, fm = k // 100, k % 100
        L = comp[k]
        lines = {}
        S = sc[sc.key == k]
        # store-level sales lines at the company category mix of gross-to-net ratios
        tot = max(L["ns"], 1e-12)
        disc_r, md_r, ret_r = L["discounts"] / tot, L["markdowns"] / tot, L["returns_value"] / tot
        store_lines = []
        for x in S.itertuples():
            ns_v = int(to_v(x.ns))
            d_v, m_v, r_v = int(to_v(x.ns * disc_r)), int(to_v(x.ns * md_r)), int(to_v(x.ns * ret_r))
            po = int(to_v(preopen[(preopen.store_id == x.store_id) & (preopen.key == k)].amount.sum()))
            store_lines.append((x.store_id, {"4000": ns_v + d_v + m_v + r_v, "4100": d_v, "4200": m_v, "4300": r_v,
                                             "6000": int(to_v(x.labour)), "6100": int(to_v(x.occupancy)),
                                             "6200": int(to_v(x.other)), "8000": po}))
        for x in preopen[(preopen.key == k) & ~preopen.store_id.isin(S.store_id)].itertuples():
            store_lines.append((x.store_id, {"8000": int(to_v(x.amount))}))
        company = {"5000": int(to_v(L["landed_cost_of_units_sold"])), "5100": int(to_v(L["shrink"])),
                   "5200": int(to_v(L["write_downs"])), "5300": int(to_v(L["supplier_rebates"])),
                   "7000": int(to_v(co[k]["dist"])), "7100": int(to_v(co[k]["marketing"])), "7200": int(to_v(co[k]["head_office"]))}
        new_dep = sum(int(to_v(c)) // n for cls, c, ks, n in vintages if ks <= k and keys.index(k) - keys.index(ks) < n)
        dep_store = sum(int(to_v(c)) // n for cls, c, ks, n in vintages if cls == "store" and ks <= k and keys.index(k) - keys.index(ks) < n)
        depreciation = run_rate + new_dep
        tot_s = lambda acc: sum(v.get(acc, 0) for _, v in store_lines)
        ns_total = tot_s("4000") - tot_s("4100") - tot_s("4200") - tot_s("4300")
        cogs = company["5000"] + company["5100"] + company["5200"] - company["5300"]
        ebitda = ns_total - cogs - tot_s("6000") - tot_s("6100") - tot_s("6200") - company["7000"] - company["7100"] - company["7200"]
        operating = ebitda - tot_s("8000") - depreciation
        days_m = int(months.loc[k].days)
        interest = int(np.floor((bal["term_loan"] + bal["revolver"]) * rate_pct / 100 * days_m / 365 + 0.5))
        pbt = operating - interest
        if fy not in pbt_ytd or (fm == 1):
            pbt_ytd[fy], tax_ytd[fy] = (0, 0) if fm == 1 else (pbt_ytd.get(fy, 0), tax_ytd.get(fy, 0))
        pbt_ytd[fy] += pbt
        tax = int(np.floor(params.value("CO-09") / 100 * max(0, pbt_ytd[fy]) + 0.5)) - tax_ytd[fy]
        tax_ytd[fy] += tax
        ni = pbt - tax
        company.update({"8200": depreciation, "9000": interest, "9100": 0, "9200": tax})

        # balance sheet
        o = dict(bal)
        src = act_wc.index[act_wc.index % 100 == fm]
        ratio = lambda col: float(wc_ratio[col][src.max()]) if len(src) else float(wc_ratio[col].mean())
        bal["inventory"] = int(to_v(cogs / SCALE * ratio("inventory")))
        bal["deposits"] = int(to_v(bal["inventory"] / SCALE * ratio("supplier_deposits")))
        bal["supplier_payables"] = int(to_v(bal["inventory"] / SCALE * ratio("supplier_payables")))
        bal["freight_payables"] = int(to_v(bal["inventory"] / SCALE * ratio("freight_duty_payables")))
        cx = capex[capex.key == k] if len(capex) else capex
        spend = int(sum(int(to_v(v)) for v in cx.spend)) if len(cx) else 0
        transfers = {"store": 0, "it": 0}
        for cls, c, ks, n in vintages:
            if ks == k:
                transfers[cls] += int(to_v(c))
        bal["cip"] = o["cip"] + spend - transfers["store"] - transfers["it"]
        bal["cost_store"] = o["cost_store"] + transfers["store"]
        bal["cost_it"] = o["cost_it"] + transfers["it"]
        dep_it_run = int(round(run_rate * it_share))
        bal["accum_store"] = o["accum_store"] + (run_rate - dep_it_run) + dep_store
        bal["accum_it"] = o["accum_it"] + dep_it_run + (new_dep - dep_store)
        term_repaid = min(repay, o["term_loan"]) if fm in (3, 6, 9, 12) else 0
        operating_cf = (ni + depreciation - (bal["inventory"] - o["inventory"]) - (bal["deposits"] - o["deposits"])
                        + (bal["supplier_payables"] - o["supplier_payables"]) + (bal["freight_payables"] - o["freight_payables"]))
        cash = o["cash"] + operating_cf - spend - term_repaid
        draw = min(max(floor_cash - cash, 0), limit - o["revolver"])
        rev_repaid = min(max(cash - floor_cash, 0), o["revolver"])
        bal["cash"] = cash + draw - rev_repaid
        bal["revolver"] = o["revolver"] + draw - rev_repaid
        bal["term_loan"] = o["term_loan"] - term_repaid
        bal["equity"] = o["equity"] + ni
        gap = _assets(bal) - _liabilities(bal) - bal["equity"]
        if gap != 0:
            raise AssertionError(f"{sid}: plan balance sheet does not balance in {k}: {gap}")
        ebitda_hist[k] = ebitda
        ks12 = [x for x in keys[keys.index(k) - 11:keys.index(k) + 1]]
        ltm = sum(ebitda_hist[x] for x in ks12) if all(x in ebitda_hist for x in ks12) else None
        net_debt = bal["term_loan"] + bal["revolver"] - bal["cash"]
        lev = net_debt / ltm if ltm and ltm > 0 else None
        cov = covenant_in_force(params, k)
        tested = k >= 202512 and fm in (3, 6, 9, 12)
        status = "not yet monitored" if k < 202512 else ("failed: covenant EBITDA not positive, lender review" if not ltm or ltm <= 0
                                                          else ("pass" if lev <= cov else "breach"))
        if k in plan_keys:
            if opening_row is None:
                opening_row = {"key": keys[keys.index(k) - 1], **o}
            ent = "COMPANY" if mode == "lrp" else None
            for store_id, v in store_lines:
                for acc, amt in v.items():
                    pnl_rows.append({"key": k, "entity_id": ent or store_id, "account_id": acc, "amount": amt})
            for acc, amt in company.items():
                pnl_rows.append({"key": k, "entity_id": "COMPANY", "account_id": acc, "amount": amt})
            cash_rows.append({"key": k, "row_type": "plan", **bal, "net_income": ni, "depreciation": depreciation,
                              "operating_cash_flow": operating_cf, "capex_paid": spend, "term_loan_repaid": term_repaid,
                              "revolver_drawn": draw, "revolver_repaid": rev_repaid, "interest_paid": interest,
                              "tax_paid": max(tax, 0), "tax_reversal": max(-tax, 0), "receipts_from_sales": ns_total,
                              "ltm": ltm, "net_debt": net_debt, "leverage": lev, "covenant_max": cov, "tested": int(tested),
                              "status": status, "liquidity": bal["cash"] + limit - bal["revolver"],
                              "net_cash_flow": bal["cash"] - o["cash"], "ebitda": ebitda, "net_sales": ns_total})
    pnl = pd.DataFrame(pnl_rows)
    if mode == "lrp":
        pnl = pnl.groupby(["key", "entity_id", "account_id"], as_index=False).amount.sum()
    return {"scenario_id": sid, "mode": mode, "growth": g, "observed": obs, "store_months": sm, "store_costs": sc,
            "company_costs": co, "rates": rates, "capex": capex, "preopen": preopen, "remodels": remodels,
            "pnl": pnl, "cash": pd.DataFrame(cash_rows), "opening": opening_row, "plan_keys": plan_keys,
            "est_keys": est_keys, "stores": stores, "cpi": cpi, "wages": wages, "rate_pct": rate_pct,
            "macro": snap.macro, "horizon_end": horizon_end,
            "snapshot_cut": (snap.as_of, snap.actuals_through, snap.last_actual_key),
            "month_start": months.start.to_dict(), "month_end": months.end.to_dict()}


def _assets(b):
    return b["cash"] + b["inventory"] + b["deposits"] + b["cip"] + b["cost_store"] - b["accum_store"] + b["cost_it"] - b["accum_it"]


def _liabilities(b):
    return b["supplier_payables"] + b["freight_payables"] + b["revolver"] + b["term_loan"]


# ======================================================================== all versions, and the published rows

def generate_plans(cfg, params: Params, published: dict) -> dict:
    """Build every generated version from its own snapshot. Forecasts take the FY2027 budget's growth assumption,
    which is part of their visible assumption set (the BUD_FY2027 budget version), never anything later."""
    out = {}
    for sid in ["BUD_FY2026", "LRP_2025", "BUD_FY2027", "FCST_FY2027_Q1", "FCST_FY2027_Q2"]:
        snap = make_snapshot(sid, published, cfg)
        bg = out[BUDGET_OF[sid]]["growth"] if sid in BUDGET_OF else None
        out[sid] = build_version(snap, params, cfg.structure_dir, bg)
    return out


def _fy(k):
    return int(k) // 100, int(k) % 100


def publish_plans(results: dict, published: dict, cfg, params: Params) -> dict:
    """Plan rows for fact_pnl_month, fact_cash_debt_month and fact_capex_month (appended to the actual rows), and
    the new tables fact_driver_plan, fact_macro_month and ref_assumptions."""
    from .finance import BALANCE_COLUMNS, LIABILITY_COLUMNS
    pnl, cash, capex, drivers = [], [], [], []
    act_pnl = published["fact_pnl_month"]
    act_cash = published["fact_cash_debt_month"]
    for sid, r in results.items():
        mode = r["mode"]
        # P&L: forecasts carry the year's actual months unchanged, then the forecast months
        if mode == "forecast":
            last = r["snapshot_cut"][2]
            a = act_pnl[(act_pnl.fiscal_year.astype(int) * 100 + act_pnl.fiscal_month.astype(int) <= last)
                        & (act_pnl.fiscal_year.astype(int) == 2027)].copy()
            a["scenario_id"] = sid
            pnl.append(a)
            c = act_cash[(act_cash.row_type == "month") & (act_cash.fiscal_year.astype(int) == 2027)
                         & (act_cash.fiscal_year.astype(int) * 100 + act_cash.fiscal_month.astype(int) <= last)].copy()
            c["scenario_id"], c["row_type"] = sid, "actual"
            cash.append(c)
        p = r["pnl"].copy()
        p.insert(0, "scenario_id", sid)
        p["fiscal_year"], p["fiscal_month"] = p.key // 100, p.key % 100
        p["amount"] = p.amount.map(fmt)
        pnl.append(p[["scenario_id", "fiscal_year", "fiscal_month", "entity_id", "account_id", "amount"]])
        rows = []
        if mode != "forecast":
            o = r["opening"]
            fy, fm = _fy(o["key"])
            rows.append({"scenario_id": sid, "fiscal_year": fy, "fiscal_month": fm, "row_type": "opening position", **_bal(o)})
        for x in r["cash"].to_dict("records"):
            fy, fm = _fy(x["key"])
            row = {"scenario_id": sid, "fiscal_year": fy, "fiscal_month": fm, "row_type": "plan", **_bal(x)}
            row.update({"net_income": fmt(x["net_income"]), "distributions": fmt(0), "cost_rounding": fmt(0),
                        "fx_transaction_gain": fmt(0), "depreciation": fmt(x["depreciation"]),
                        "receipts_from_sales": fmt(x["receipts_from_sales"]), "interest_paid": fmt(x["interest_paid"]),
                        "tax_paid": fmt(x["tax_paid"]), "tax_reversal_received": fmt(x["tax_reversal"]),
                        "operating_cash_flow": fmt(x["operating_cash_flow"]), "capex_paid": fmt(x["capex_paid"]),
                        "term_loan_repaid": fmt(x["term_loan_repaid"]), "revolver_drawn": fmt(x["revolver_drawn"]),
                        "revolver_repaid": fmt(x["revolver_repaid"]), "distributions_paid": fmt(0),
                        "net_cash_flow": fmt(x["net_cash_flow"]),
                        "ltm_covenant_ebitda": "" if x["ltm"] is None else fmt(x["ltm"]), "net_debt": fmt(x["net_debt"]),
                        "leverage": "" if x["leverage"] is None else f"{x['leverage']:.4f}",
                        "covenant_test_month": x["tested"], "covenant_status": x["status"],
                        "covenant_max": f"{x['covenant_max']:.2f}",
                        "headroom": "" if x["leverage"] is None else f"{x['covenant_max'] - x['leverage']:.4f}",
                        "internal_policy_met": "" if x["key"] < 202512 else int(x["leverage"] is not None and
                                                                                 x["leverage"] <= x["covenant_max"] - params.value("CAP-06")),
                        "liquidity": fmt(x["liquidity"]), "liquidity_shortfall": int(x["liquidity"] < to_v(params.value("CAP-07"))),
                        "cash_floor_shortfall": int(x["cash"] < to_v(params.value("CAP-08")))})
            rows.append(row)
        cash.append(pd.DataFrame(rows))
        if len(r["capex"]):
            cx = r["capex"][r["capex"].key.isin(r["plan_keys"])].copy()
            cx = cx.groupby(["project_id", "project_type", "store_id", "key"], as_index=False) \
                .agg(spend=("spend", "sum"), in_service_date=("in_service_date", "first"))
            capex.append(pd.DataFrame({"scenario_id": sid, "project_id": cx.project_id, "project_type": cx.project_type,
                                       "store_id": cx.store_id, "fiscal_year": cx.key // 100, "fiscal_month": cx.key % 100,
                                       "spend": cx.spend.map(lambda v: fmt(int(to_v(v)))),
                                       "in_service_date": cx.in_service_date.map(lambda d: d.isoformat() if isinstance(d, date) else "")}))
        drivers.append(_drivers(sid, r))
    cash_df = pd.concat(cash, ignore_index=True)
    for c in ("covenant_test_month", "internal_policy_met", "liquidity_shortfall", "cash_floor_shortfall"):
        cash_df[c] = pd.to_numeric(cash_df[c].replace("", np.nan)).astype("Int64")
    cols = list(act_cash.columns)
    return {"fact_pnl_month": pd.concat(pnl, ignore_index=True),
            "fact_cash_debt_month": cash_df.reindex(columns=cols),
            "fact_capex_month": pd.concat(capex, ignore_index=True),
            "fact_driver_plan": pd.concat(drivers, ignore_index=True),
            "fact_macro_month": macro_table(results, cfg),
            "ref_assumptions": assumptions_table(results, params)}


def _bal(b: dict) -> dict:
    nfa = b["cost_store"] - b["accum_store"] + b["cost_it"] - b["accum_it"]
    return {"cash": fmt(b["cash"]), "inventory": fmt(b["inventory"]), "supplier_deposits": fmt(b["deposits"]),
            "construction_in_progress": fmt(b["cip"]), "fixed_assets_cost_store": fmt(b["cost_store"]),
            "fixed_assets_cost_it": fmt(b["cost_it"]), "accumulated_depreciation_store": fmt(b["accum_store"]),
            "accumulated_depreciation_it": fmt(b["accum_it"]), "net_fixed_assets": fmt(nfa), "total_assets": fmt(_assets(b)),
            "supplier_payables": fmt(b["supplier_payables"]), "freight_duty_payables": fmt(b["freight_payables"]),
            "revolver": fmt(b["revolver"]), "term_loan": fmt(b["term_loan"]), "total_liabilities": fmt(_liabilities(b)),
            "equity": fmt(b["equity"])}


def _drivers(sid: str, r: dict) -> pd.DataFrame:
    rows = []
    sm = r["store_months"]
    sm = sm[sm.key.isin(r["plan_keys"])]
    sc = r["store_costs"].set_index(["store_id", "key"])
    add = lambda k, ent, drv, val, unit: rows.append({"scenario_id": sid, "fiscal_year": k // 100, "fiscal_month": k % 100,
                                                      "entity_id": ent, "driver": drv, "value": f"{val:.6f}", "unit": unit})
    if r["mode"] != "lrp":
        for x in sm.itertuples():
            add(x.key, x.store_id, "transactions", x.trx, "transactions")
            add(x.key, x.store_id, "average_ticket", x.ticket, "CAD")
            if (x.store_id, x.key) in sc.index:
                add(x.key, x.store_id, "labour_hours", sc.loc[(x.store_id, x.key)].hours, "hours")
    opens = r["stores"].assign(k=lambda d: d.open_d)
    for k in r["plan_keys"]:
        g = sm[sm.key == k]
        add(k, "COMPANY", "transactions", g.trx.sum(), "transactions")
        add(k, "COMPANY", "average_ticket", g.ns.sum() / max(g.trx.sum(), 1e-9), "CAD")
        add(k, "COMPANY", "stores_trading", float((g.trx > 0).sum()), "stores")
        add(k, "COMPANY", "comparable_transactions_growth", 100 * r["growth"].trx, "%")
        add(k, "COMPANY", "comparable_ticket_growth", 100 * r["growth"].ticket, "%")
        rt = r["rates"][k]
        for c in CATS:
            add(k, c, "net_sales_share", 100 * rt["shares"].get(c, 0.0), "%")
            rr = rt["ratios"][c]
            add(k, c, "cost_of_goods_rate", 100 * (rr["landed_cost_of_units_sold"] + rr["shrink"] + rr["write_downs"]
                                                  - rr["supplier_rebates"]), "% of net sales")
        add(k, "COMPANY", "openings", float(((opens.k >= r["month_start"][k]) & (opens.k <= r["month_end"][k])).sum()), "stores")
    return pd.DataFrame(rows)


def macro_table(results: dict, cfg) -> pd.DataFrame:
    """fact_macro_month: per version, every calendar month from January 2024 to the end of its horizon: CPI by
    geography, USD/CAD, prime and minimum wages, each tagged observed, outlook or authored, with its source. The
    ACT rows hold the observed series."""
    rows = []
    src = cfg.calibration_sources
    cpi_all = pd.read_csv(src / "cpi_allitems_2014_2026.csv")
    fx_all = pd.read_csv(src / "usdcad_monthly_2024_2026.csv")
    prime_all = pd.read_csv(src / "overnight_prime_monthly_2024_2026.csv")
    mw_all = pd.read_csv(src / "minimum_wage_2022_2026.csv")
    mw_all["d"] = pd.to_datetime(mw_all.effective_date).dt.date
    start = pd.Period("2024-01", freq="M")
    reg = pd.read_csv(src.parent / "benchmark_sources.csv").set_index("source_id").retrieval_date
    retrieved = lambda sid_: str(reg.get(sid_, ""))       # ACT rows: the final historical dataset, as retrieved

    def add(sid, asof, per, series, geo, val, unit, vtype, source):
        rows.append({"scenario_id": sid, "as_of_date": asof, "period": str(per), "series": series, "geography": geo,
                     "value": f"{val:.4f}", "unit": unit, "value_type": vtype, "source_id": source})

    def wage_at(name, p, wages=None):
        w = mw_all[(mw_all.province == name) & (mw_all.d <= p.to_timestamp(how="end").date())].sort_values("d")
        return float(w.general_minimum_wage_cad.iloc[-1])

    last_act = pd.Period(cpi_all.ref_date.max(), freq="M")
    for _, r in cpi_all.iterrows():
        p = pd.Period(r.ref_date, freq="M")
        if p >= start:
            add("ACT", retrieved("GOV-STC-CPI"), p, "cpi_all_items", r.geo, float(r.value_2002_100), "2002=100", "observed", "GOV-STC-CPI")
    for _, r in fx_all.iterrows():
        add("ACT", retrieved("GOV-BOC-FX"), pd.Period(r.iloc[0], freq="M"), "usdcad", "Canada", float(r.iloc[1]), "CAD per USD", "observed", "GOV-BOC-FX")
    pcol = ["prime_month_avg_derived"]
    for _, r in prime_all.iterrows():
        add("ACT", retrieved("GOV-BOC-PRIME"), pd.Period(r.iloc[0], freq="M"), "prime_rate", "Canada", float(r[pcol[0]] if pcol else r.iloc[-1]), "%", "observed", "GOV-BOC-PRIME")
    p = start
    while p <= last_act:
        for code, name in PROVINCE_NAME.items():
            add("ACT", retrieved(f"GOV-MW-{code}"), p, "minimum_wage", name, wage_at(name, p), "CAD per hour", "observed", f"GOV-MW-{code}")
        p += 1
    for sid, r in results.items():
        m = r["macro"]
        asof = r["snapshot_cut"][0].isoformat()
        end = pd.Period(r["horizon_end"], freq="M")
        last_obs = m["cpi"]["Canada"].index.max()
        q = m["mpr"][m["mpr"].period_type == "quarter"]
        last_anchor = max(pd.Period(x, freq="Q").asfreq("M", how="start") + 1 for x in q.period)
        mpr_src = m["mpr"].source_id.iat[0]
        for geo, s in r["cpi"].items():
            for per, v in s.items():
                if per < start or per > end:
                    continue
                vt, sc = ("observed", "GOV-STC-CPI") if per <= last_obs else (("outlook", mpr_src) if per <= last_anchor else ("authored", "PV-09"))
                add(sid, asof, per, "cpi_all_items", geo, v, "2002=100", vt, sc)
        fx_last = pd.Period(m["usdcad_month"], freq="M")
        per = start
        while per <= end:
            if per <= fx_last:
                v = fx_all[fx_all.iloc[:, 0] == str(per)].iloc[0, 1]
                add(sid, asof, per, "usdcad", "Canada", float(v), "CAD per USD", "observed", "GOV-BOC-FX")
            else:
                add(sid, asof, per, "usdcad", "Canada", m["usdcad"], "CAD per USD", "authored", "PV-07")
            per += 1
        per = start
        asof_p = pd.Period(r["snapshot_cut"][0], freq="M")
        while per <= end:
            if per < asof_p:
                row = prime_all[prime_all.iloc[:, 0] == str(per)]
                add(sid, asof, per, "prime_rate", "Canada", float(row[pcol[0]].iat[0] if pcol else row.iloc[0, -1]), "%", "observed", "GOV-BOC-PRIME")
            else:
                add(sid, asof, per, "prime_rate", "Canada", m["overnight"] + PRIME_SPREAD_OVER_OVERNIGHT, "%", "authored", "PV-08")
            per += 1
        known = m["min_wage"]
        for code, w in r["wages"].items():
            name = PROVINCE_NAME[code]
            first_authored = _add_years(known[known.province == name].d.max(), 1)
            per = start
            while per <= end:
                d_end = per.to_timestamp(how="end").date()
                if d_end < r["snapshot_cut"][0] or d_end < w.index[0]:
                    v, vt, sc = wage_at(name, per), "observed", f"GOV-MW-{code}"
                else:
                    v = float(w[w.index <= d_end].iloc[-1])
                    vt, sc = ("outlook", f"GOV-MW-{code}") if d_end < first_authored else ("authored", "PV-10")
                add(sid, asof, per, "minimum_wage", name, v, "CAD per hour", vt, sc)
                per += 1
    return pd.DataFrame(rows)



def assumptions_table(results: dict, params: Params) -> pd.DataFrame:
    """ref_assumptions: every assumption a generated version used, under its own assumption set (spec 15A)."""
    rows = []
    for sid, r in results.items():
        aset = f"AS_{sid}"
        asof, thru, _ = r["snapshot_cut"]
        years = PLAN_YEARS[sid]
        f_from, f_to = r["month_start"][r["plan_keys"][0]].isoformat(), r["horizon_end"].isoformat()

        def add(aid, name, value, unit, scope, origin, source, rationale, confidence, used_by, ef=f_from, et=f_to):
            rows.append({"assumption_id": aid, "name": name, "value": value, "unit": unit, "scope": scope,
                         "effective_from": ef, "effective_to": et, "assumption_set_id": aset, "origin": origin,
                         "source": source, "rationale": rationale, "confidence": confidence, "used_by": used_by})

        g, obs = r["growth"], r["observed"]
        origin = "observed" if g.source.startswith("observed") else ("authored" if "fallback" in g.source or "public" in g.source else "management plan")
        add("PV-02a", "Comparable transactions growth", f"{100 * g.trx:.4f}", "%", "company", origin,
            "fact_traffic_day" if origin == "observed" else ("GR-01" if origin == "authored" else "FC-01"), g.source, "medium", "traffic plan")
        add("PV-02b", "Comparable ticket growth", f"{100 * g.ticket:.4f}", "%", "company", origin,
            "fact_sales_category_day" if origin == "observed" else ("GR-02" if origin == "authored" else "FC-01"), g.source, "medium", "ticket plan")
        if obs.get("quarters", 0):
            add("PV-02c", "Observed comparable transactions growth, year to date", f"{100 * obs['trx']:.4f}", "%", "company", "observed",
                "fact_traffic_day", f"Matched store-days, mature stores, {obs['quarters']} full quarters, {obs['store_days']} store-day pairs",
                "high", "growth assumption", ef=r["month_start"][min(r["month_start"])].isoformat(), et=thru.isoformat())
            add("PV-02d", "Observed comparable ticket growth, year to date", f"{100 * obs['ticket']:.4f}", "%", "company", "observed",
                "fact_sales_category_day", "Same matched store-days", "high", "growth assumption",
                ef=r["month_start"][min(r["month_start"])].isoformat(), et=thru.isoformat())
        if "weight" in obs:
            add("FC-01", "Year-to-date weight in forecast comparable growth", f"{obs['weight']:.4f}", "share", "company", "authored",
                "FC-01", "Months of actuals / 12, fixed before generation", "high", "growth assumption")
        m = r["macro"]
        add("PV-07", "USD/CAD outlook", f"{m['usdcad']:.4f}", "CAD per USD", "company", "authored", "GOV-BOC-FX",
            f"Kettlerock's authored assumption: held flat at the {m['usdcad_month']} monthly average, the latest published on the as-of date", "low", "landed cost")
        add("PV-08", "Prime rate outlook", f"{m['overnight'] + PRIME_SPREAD_OVER_OVERNIGHT:.4f}", "%", "company", "authored", "GOV-BOC-PRIME",
            "Kettlerock's authored assumption: the overnight target on the as-of date + 2.20, held flat; the Bank publishes no rate path", "low", "interest")
        q = m["mpr"][m["mpr"].period_type == "quarter"]
        add("PV-09", "CPI outlook", "; ".join(f"{a} {v}" for a, v in zip(q.period, q.cpi_inflation_pct)), "% year over year", "Canada and provinces",
            "authored", m["mpr"].source_id.iat[0],
            f"Reported quarterly anchor rates from the Bank of Canada report of {m['mpr_date']}; monthly rates interpolated between them and beyond the last one 2.0% (Kettlerock's authored extrapolation anchored to the 2% target), national rate applied to each province",
            "medium", "occupancy, fixed costs, wages")
        add("PV-10", "Minimum wage outlook", "increases effective within 6 months known; later ones at projected CPI", "rule", "provinces",
            "authored", "GOV-MW-ON;GOV-MW-QC;GOV-MW-NS;GOV-MW-NB", "Authored approximation of provincial announcement lead times", "medium", "labour")
        for sid_s, lst in r["remodels"].items():
            for x in lst:
                add("PV-05", "Remodel lift", f"{100 * (x.lift - 1):.4f}", "% of transactions", sid_s,
                    "observed" if x.source == "observed" else "authored", "fact_traffic_day" if x.source == "observed" else "SE-19",
                    f"Reopening {x.reopen}: {x.source}", "medium" if x.source == "observed" else "low", "traffic plan",
                    ef=x.reopen.isoformat(), et=f_to)
        for s_ in r["stores"].itertuples():
            if s_.open_d > thru:
                add("PV-01" if not str(s_.store_id).startswith("LRP") else "PV-11", "Store opening", s_.open_d.isoformat(), "date",
                    f"{s_.store_id} ({s_.province})", "management plan",
                    "dim_store" if not str(s_.store_id).startswith("LRP") else "lrp_2025_openings.csv",
                    "Committed 12 months before its fiscal opening month" if not str(s_.store_id).startswith("LRP")
                    else "Board plan to 60 stores by FY2030 at the end-FY2025 province mix", "high", "traffic, capex, pre-opening",
                    ef=s_.open_d.isoformat())
        for c, v in r["rates"].get("_lc_index", {}).items():
            add("PV-13", "Landed-cost index", f"{v:.6f}", "ratio", CATS[c], "observed", "fact_cost_history;GOV-BOC-FX",
                "Trailing 52 weeks of item units at the supplier costs in effect on the as-of date and the FX outlook, over their actual landed cost",
                "high", "cost of goods")
        for fy in years:
            key = {2025: "CO-11a", 2026: "CO-11b", 2027: "CO-11c"}.get(fy)
            val = params.value(key) if key else None
            add("CO-11", "Marketing budget", f"{val:.2f}" if val is not None else "CO-03 x planned transactions x SE-06", "CAD",
                f"FY{fy}", "management plan", key or "CO-03", "Fixed before the year begins", "high", "marketing",
                ef=r["month_start"][fy * 100 + 1].isoformat(), et=r["month_end"][fy * 100 + 12].isoformat())
        if r["est_keys"]:
            add("PV-16", "Estimate for the rest of the current year", "public-plan shape x observed level" if "fallback" in g.source
                else "observed comparable growth on last year", "method", "stores", "authored", "IN-04" if "fallback" in g.source else "PV-02",
                "No earlier year exists to grow from" if "fallback" in g.source else "Same method as the budget, at the observed rate",
                "low" if "fallback" in g.source else "medium", "base year",
                ef=r["month_start"][r["est_keys"][0]].isoformat(), et=r["month_end"][r["est_keys"][-1]].isoformat())
        if r["mode"] == "lrp":
            add("PV-17", "Fixed head office and distribution per trading store-day",
                f"head office {params.value('CO-12b'):.6f}; distribution {params.value('CO-10c'):.6f}", "CAD per store-day, Jan 2025 prices",
                "company", "authored", "CO-12b;CO-10c",
                "CO-12a and CO-10a divided by FY2026 base-world trading store-days, times planned trading store-days, "
                "indexed by Canada CPI between the Januaries before each year; the per-unit distribution rate CO-10b is not scaled",
                "low", "head office, distribution")
        add("PV-14", "Working capital", "same-month ratios", "rule", "company", "authored", "fact_cash_debt_month",
            "Inventory = planned cost of goods x the latest same-month ratio of closing inventory to cost of goods; deposits and payables in proportion to inventory",
            "medium", "balance sheet")
        add("PV-15", "Depreciation", "run-rate + new assets", "rule", "company", "authored", "fact_cash_debt_month",
            "Last actual month's depreciation held flat, plus straight-line depreciation of planned capex from its in-service month; no retirements",
            "medium", "P&L, balance sheet")
    return pd.DataFrame(rows)


def plan_vs_actual(pnl: pd.DataFrame, dim_account: pd.DataFrame) -> pd.DataFrame:
    """Each generated version against the actuals for the months both cover: net sales, adjusted EBITDA and
    net income, with the variance in dollars and percent."""
    sign = dim_account.set_index("account_id").sign
    p = pnl.assign(a=_num(pnl.amount) * pnl.account_id.map(sign), key=pnl.fiscal_year.astype(int) * 100 + pnl.fiscal_month.astype(int))
    ns = p[p.account_id.astype(str).str.startswith("4")].groupby(["scenario_id", "key"]).a.sum()
    eb = p[p.account_id.astype(str) < "8000"].groupby(["scenario_id", "key"]).a.sum()
    ni = p.groupby(["scenario_id", "key"]).a.sum()
    rows = []
    act_keys = set(ns.loc["ACT"].index)
    for sid in GENERATED:
        ks = sorted(set(ns.loc[sid].index) & act_keys)
        if sid.startswith("FCST"):
            last = int(sid[-1]) * 3
            ks = [k for k in ks if k % 100 > last]
        if not ks:
            continue
        for name, s in (("net_sales", ns), ("adjusted_ebitda", eb), ("net_income", ni)):
            plan, act = s.loc[sid].reindex(ks).sum(), s.loc["ACT"].reindex(ks).sum()
            rows.append({"scenario_id": sid, "months": f"{ks[0]}-{ks[-1]}", "measure": name, "plan": plan, "actual": act,
                         "variance": act - plan, "variance_pct": 100 * (act - plan) / abs(plan) if plan else np.nan})
    return pd.DataFrame(rows)


# ======================================================================== the firewall test

def _times(t, mask, col, k):
    """Multiply a column on the masked rows, keeping its type (string columns stay strings)."""
    new = pd.to_numeric(t.loc[mask, col]).astype(float) * k
    if pd.api.types.is_string_dtype(t[col]) or t[col].dtype == object:
        t.loc[mask, col] = new.map(lambda x: f"{x:.4f}")
    else:
        t.loc[mask, col] = new.astype(t[col].dtype)


def perturb_after_cutoffs(published: dict, snap) -> dict:
    """Change everything a version must not see: actuals after its actuals-through date, cost changes after its
    as-of date, uncommitted stores, and the renewed rent of leases renewed after its as-of date."""
    p = {k: v.copy() for k, v in published.items()}
    thru, as_of, last = snap.actuals_through, snap.as_of, snap.last_actual_key
    for name in ("fact_traffic_day", "fact_sales_category_day"):
        t = p[name]
        late = t.date.map(_d) > thru
        for c in t.columns:
            if c in ("transactions", "net_sales", "gross_sales", "discounts", "markdowns", "returns_value", "units_sold",
                     "net_units", "landed_cost_of_units_sold"):
                _times(t, late, c, 3)
    iw = p["fact_sales_item_week"]
    dd = p["dim_date"].assign(d=lambda x: x.date.map(_d))
    week_end = dd.groupby(["fiscal_year", "fiscal_week"]).d.max()
    late = pd.Series([week_end[(y, w)] > thru for y, w in zip(iw.fiscal_year, iw.fiscal_week)], index=iw.index)
    for c in ("units_sold", "units_returned", "net_units", "net_sales", "landed_cost_of_units_sold"):
        _times(iw, late, c, 3)
    for name in ("fact_pnl_month", "fact_store_cost_month", "fact_inventory_month", "fact_capex_month"):
        t = p[name]
        late = t.fiscal_year.astype(int) * 100 + t.fiscal_month.astype(int) > last
        col = {"fact_pnl_month": "amount", "fact_store_cost_month": "amount", "fact_capex_month": "spend",
               "fact_inventory_month": "closing_inventory"}[name]
        t.loc[late, col] = "123456.0000"
    cd = p["fact_cash_debt_month"]
    late = cd.fiscal_year.astype(int) * 100 + cd.fiscal_month.astype(int) > last
    cd.loc[late, ["cash", "inventory", "equity"]] = "1.0000"
    ch = p["fact_cost_history"]
    late = ch.effective_date.map(_d) > as_of
    _times(ch, late, "supplier_cost", 2)
    st = p["dim_store"]
    hidden = st.open_date.map(lambda d: commitment_date(snap.months, _d(d)) > as_of and _d(d) > thru)
    _times(st, hidden, "selling_sq_ft", 2)
    _times(st, hidden, "annual_occupancy_cost", 2)
    renewed = (st.lease_term_start.map(_d) > as_of) & (st.lease_renewals_taken.astype(int) >= 1)
    _times(st, renewed, "annual_occupancy_cost", 2)
    return p


def perturb_macro_sources(sources, as_of: date, out_dir) -> None:
    """Write copies of the macro source files into out_dir with every value a version on as_of could not have
    seen changed: CPI not yet published, monthly FX for months not yet closed, overnight rates after the as-of
    date, Bank of Canada reports published later, and minimum-wage increases beyond the known window."""
    import shutil
    from pathlib import Path
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in Path(sources).glob("*.csv"):
        shutil.copy(f, out_dir / f.name)
    shutil.copy(Path(sources).parent / "benchmark_sources.csv", out_dir.parent / "benchmark_sources.csv")
    c = pd.read_csv(out_dir / "cpi_allitems_2014_2026.csv")
    late = pd.PeriodIndex(c.ref_date, freq="M").map(lambda p: p.to_timestamp(how="end").date() + timedelta(days=CPI_PUBLICATION_DAYS) > as_of)
    c.loc[np.asarray(late), "value_2002_100"] *= 1.5
    c.to_csv(out_dir / "cpi_allitems_2014_2026.csv", index=False)
    fx = pd.read_csv(out_dir / "usdcad_monthly_2024_2026.csv")
    late = pd.PeriodIndex(fx.iloc[:, 0], freq="M").map(lambda p: p.to_timestamp(how="end").date() >= as_of)
    fx.iloc[np.asarray(late), 1] *= 1.5
    fx.to_csv(out_dir / "usdcad_monthly_2024_2026.csv", index=False)
    on = pd.read_csv(out_dir / "overnight_target_daily_2024_2026.csv")
    on.loc[pd.to_datetime(on.date).dt.date > as_of, "overnight_target_pct"] += 3
    on.to_csv(out_dir / "overnight_target_daily_2024_2026.csv", index=False)
    m = pd.read_csv(out_dir / "boc_mpr_cpi_projections.csv")
    m.loc[pd.to_datetime(m.report_date).dt.date > as_of, "cpi_inflation_pct"] += 5
    m.to_csv(out_dir / "boc_mpr_cpi_projections.csv", index=False)
    w = pd.read_csv(out_dir / "minimum_wage_2022_2026.csv")
    w.loc[pd.to_datetime(w.effective_date).dt.date > _add_months(as_of, WAGE_KNOWN_MONTHS), "general_minimum_wage_cad"] *= 2
    w.to_csv(out_dir / "minimum_wage_2022_2026.csv", index=False)


def version_outputs(r: dict, cfg, params: Params) -> dict:
    """Every generated output of one version, for the firewall comparison."""
    cx = r["capex"]
    cx = cx[cx.key.isin(r["plan_keys"])] if len(cx) else cx
    macro = macro_table({r["scenario_id"]: r}, cfg)
    return {"pnl": r["pnl"], "cash": r["cash"], "capex": cx, "store_months": r["store_months"],
            "store_costs": r["store_costs"], "drivers": _drivers(r["scenario_id"], r),
            "assumptions": assumptions_table({r["scenario_id"]: r}, params),
            "macro": macro[macro.scenario_id != "ACT"]}


def firewall_differences(actuals: dict, results: dict, cfg, params: Params) -> dict:
    """The firewall test for every generated version: change everything after its cut-offs (actuals, cost
    changes, uncommitted stores, renewed rents and unpublished macro data), rebuild it, and compare every output.
    Returns {scenario_id: None if identical, else the first output that changed}."""
    import dataclasses
    import tempfile
    from pathlib import Path
    out = {}
    for sid in GENERATED:
        snap = make_snapshot(sid, actuals, cfg)
        bg = results[BUDGET_OF[sid]]["growth"] if sid in BUDGET_OF else None
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "sources"
            perturb_macro_sources(cfg.calibration_sources, snap.as_of, src)
            cfg2 = dataclasses.replace(cfg, calibration_sources=src)
            again = build_version(make_snapshot(sid, perturb_after_cutoffs(actuals, snap), cfg2), params,
                                  cfg.structure_dir, bg)
            before, after = version_outputs(results[sid], cfg, params), version_outputs(again, cfg2, params)
        out[sid] = None
        for name in before:
            if not before[name].reset_index(drop=True).equals(after[name].reset_index(drop=True)):
                out[sid] = name
                break
    return out
