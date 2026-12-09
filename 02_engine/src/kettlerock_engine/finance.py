"""Milestone 6: store costs, company costs, capital and cash.

Reads the traffic and sales history (Milestones 3 and 4) and the inventory ledger and purchase records
(Milestone 5), and produces, for every fiscal month of the history:

1. Store costs (SE-20 to SE-23): labour hours and cost by day, occupancy accrued every day from opening with
   the step at lease renewal, card fees and fixed other store costs.
2. Company costs (CO-10 to CO-13): distribution (fixed part indexed to CPI plus a rate per net unit sold),
   marketing (the budget fixed before the year), head office (fixed, indexed to CPI), pre-opening costs.
3. Capital (CAP-09 to CAP-11): new-store, remodel and maintenance spending, construction in progress,
   straight-line depreciation with the full-month convention, retirement of fully depreciated assets, and
   the modelled opening fixed assets.
4. Purchases and payables (WC-09, WC-10): supplier payables, import deposits and balances, the FX
   transaction gain, freight and duty payables, each paid on its due date.
5. The month: interest on opening balances (CAP-13), year-to-date tax (CO-15), the term-loan schedule
   (CAP-12), the revolver rule (CAP-14), the covenant (CAP-15), the balance sheet and the equity
   roll-forward (CAP-17, CAP-18).

Every amount is an integer number of $0.0001 (SCALE), so every roll-forward and the balance-sheet identity
tie exactly. Published tables show the amounts in dollars to four decimals.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .params import Params
from .traffic import PROVINCE_NAME, STATUS_OPEN, STATUS_REDUCED

SCALE = 10_000                     # amounts in units of $0.0001
STORE_YEAR_DAYS = 364              # SE-21, SE-23, CO-06: annual store amounts accrue at 1/364 a day
INTEREST_DAY_BASIS = 365           # CAP-13
PRIME_SPREAD_OVER_OVERNIGHT = 2.20  # MAC-02: prime = overnight target + 2.20 points
FIRST_LEASE_YEARS, RENEWAL_YEARS = 10, 5   # dim_store lease terms: a 10-year first lease, then 5-year renewals
COVENANT_FROM = 202512             # CAP-15: Q4 FY2025, the first quarter end with 12 months of history
QUARTER_END_MONTHS = (3, 6, 9, 12)
STORE_ASSETS, IT_ASSETS = "store_assets", "it_and_pos"


def to_v(x) -> np.ndarray:
    """Dollars to integer $0.0001, half up."""
    return np.floor(np.asarray(x, dtype=float) * SCALE + 0.5).astype(np.int64)


def fmt(v) -> str:
    return f"{int(v) / SCALE:.4f}"


# ---------------------------------------------------------------- macro inputs

def cpi_table(sources_dir) -> dict:
    """All-items CPI (2002 = 100) by geography and calendar month."""
    c = pd.read_csv(sources_dir / "cpi_allitems_2014_2026.csv")
    c["m"] = pd.PeriodIndex(c.ref_date, freq="M")
    return {g: s.set_index("m").value_2002_100.astype(float) for g, s in c.groupby("geo")}


def cpi_index(cpi: pd.Series, fiscal_year: int, base_fiscal_year: int = 2026) -> float:
    """CO-10, CO-12, SE-23: change in CPI between the Januaries before the two fiscal years."""
    jan = lambda fy: pd.Period(f"{fy - 1}-01", freq="M")
    return float(cpi[jan(fiscal_year)] / cpi[jan(base_fiscal_year)])


def minimum_wage(sources_dir, days: list) -> dict:
    """MAC-04: the general minimum wage in force on each day, by province code."""
    mw = pd.read_csv(sources_dir / "minimum_wage_2022_2026.csv")
    mw["d"] = pd.to_datetime(mw.effective_date).dt.date
    out = {}
    for code, name in PROVINCE_NAME.items():
        w = mw[mw.province == name].sort_values("d")
        eff, val = w.d.to_numpy(), w.general_minimum_wage_cad.astype(float).to_numpy()
        idx = np.searchsorted(eff, np.array(days), side="right") - 1
        if (idx < 0).any():
            raise ValueError(f"No minimum wage in force for {name} on some days")
        out[code] = pd.Series(val[idx], index=days)
    return out


def prime_daily(sources_dir, days: list) -> np.ndarray:
    """MAC-02: prime rate in % per calendar day, the overnight target carried over weekends and holidays."""
    o = pd.read_csv(sources_dir / "overnight_target_daily_2024_2026.csv")
    o["d"] = pd.to_datetime(o.date).dt.date
    s = o.set_index("d").overnight_target_pct.astype(float)
    full = s.reindex(pd.date_range(min(s.index), max(days), freq="D").date).ffill()
    v = full.reindex(days).to_numpy()
    if np.isnan(v).any():
        raise ValueError("The overnight target is missing for some history days")
    return v + PRIME_SPREAD_OVER_OVERNIGHT


# ---------------------------------------------------------------- 1. store costs

def store_costs(cfg, params: Params, tables: dict, traffic: pd.DataFrame, sales: dict, days: list) -> pd.DataFrame:
    """One row per store-day of the history: labour hours and cost, occupancy, card fees, fixed other store
    costs, net sales and net units (all money in $0.0001)."""
    f = traffic[["date", "store_id", "province", "status", "transactions", "fiscal_year"]].reset_index(drop=True).copy()
    open_full = params.value("SE-10a") / 7
    open_hours = np.select([f.status == STATUS_OPEN, f.status == STATUS_REDUCED],
                           [open_full, open_full * params.value("CAL-03")], 0.0)
    f["hours"] = params.value("SE-10b") * open_hours + params.value("SE-10c") * f.transactions.to_numpy()
    mw = minimum_wage(cfg.calibration_sources, days)
    wage = np.empty(len(f))
    for code, s in mw.items():
        m = (f.province == code).to_numpy()
        wage[m] = s.reindex(f.date[m]).to_numpy()
    f["hourly_cost"] = wage * params.value("MAC-08")
    f["labour"] = to_v(f.hours.to_numpy() * f.hourly_cost.to_numpy())

    cpi = cpi_table(cfg.calibration_sources)
    store = tables["dim_store"].set_index("store_id")
    occ = np.zeros(len(f))
    fixed_rate = np.zeros(len(f))
    for sid, idx in f.groupby("store_id").indices.items():
        s = store.loc[sid]
        annual = float(s.annual_occupancy_cost)
        prov_cpi = cpi[PROVINCE_NAME[s.province]]
        a = np.full(len(idx), annual)
        renewal = date.fromisoformat(s.lease_term_start)
        if int(s.lease_renewals_taken) >= 1 and days[0] < renewal <= days[-1]:
            prev = (_add_years(renewal, -RENEWAL_YEARS) if int(s.lease_renewals_taken) >= 2
                    else date.fromisoformat(s.open_date))
            step = prov_cpi[pd.Period(renewal, freq="M")] / prov_cpi[pd.Period(prev, freq="M")] - 1
            a = np.where(f.date.to_numpy()[idx] < renewal, annual / (1 + step), annual)
        occ[idx] = a / STORE_YEAR_DAYS
        fy = f.fiscal_year.to_numpy()[idx]
        index = np.array([cpi_index(prov_cpi, y) for y in fy])
        fixed_rate[idx] = params.value("SE-23") * float(s.selling_sq_ft) * index / STORE_YEAR_DAYS
    f["occupancy"] = to_v(occ)
    net_cents = (sales["gross"].astype(np.int64) - sales["discount"].astype(np.int64)
                 - sales["markdown"].astype(np.int64) - sales["returns"].astype(np.int64)).sum(axis=1)
    f["net_sales"] = net_cents * 100
    f["net_units"] = (sales["units_sold"].astype(np.int64) - sales["units_returned"].astype(np.int64)).sum(axis=1)
    f["card_fees"] = np.floor(f.net_sales.to_numpy() * params.value("SE-22") / 100 + 0.5).astype(np.int64)
    f["fixed_other"] = to_v(fixed_rate)
    f["other_store"] = f.card_fees + f.fixed_other
    return f


def _add_years(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:                                      # 29 February
        return d.replace(year=d.year + n, day=28)


# ---------------------------------------------------------------- 2. company costs

def company_costs(cfg, params: Params, months: pd.DataFrame, net_units_month: pd.Series,
                  dim_date: pd.DataFrame) -> pd.DataFrame:
    """One row per fiscal month: distribution (fixed, variable), marketing and head office, in $0.0001."""
    cpi = cpi_table(cfg.calibration_sources)["Canada"]
    year_days = dim_date.groupby("fiscal_year").size()
    budget = {2025: params.value("CO-11a"), 2026: params.value("CO-11b"), 2027: params.value("CO-11c")}
    rows = []
    for _, m in months.iterrows():
        fy = int(m.key) // 100
        share = ((m.end - m.start).days + 1) / year_days[fy]
        ix = cpi_index(cpi, fy)
        rows.append({"key": int(m.key),
                     "dist_fixed": int(to_v(params.value("CO-10a") * ix * share)),
                     "dist_variable": int(to_v(params.value("CO-10b") * net_units_month[m.key])),
                     "marketing": int(to_v(budget[fy] * share)),
                     "head_office": int(to_v(params.value("CO-12a") * ix * share))})
    return pd.DataFrame(rows).set_index("key")


def pre_opening(params: Params, tables: dict, months: pd.DataFrame) -> pd.DataFrame:
    """CO-13: SE-16 expensed in the fiscal month before the opening month."""
    keys = list(months.key)
    rows = []
    for _, s in tables["dim_store"].iterrows():
        k = _month_index(months, date.fromisoformat(s.open_date))
        if k is not None and k >= 1:
            rows.append({"store_id": s.store_id, "key": keys[k - 1], "amount": int(to_v(params.value("SE-16")))})
    return pd.DataFrame(rows)


def _month_index(months: pd.DataFrame, d: date) -> int | None:
    hit = np.nonzero(((months.start <= d) & (months.end >= d)).to_numpy())[0]
    return int(hit[0]) if len(hit) else None


# ---------------------------------------------------------------- 3. capital

@dataclass
class Vintage:
    """A group of assets of one class placed in service together."""
    asset_class: str
    cost: int                      # $0.0001
    life_months: int
    done_at_open: int              # months depreciated before the history (calendar months)
    start: int | None              # index of the in-service fiscal month in the history (None: before it)

    def schedule(self, n: int) -> int:
        """Accumulated depreciation after n months: straight line, exact to $0.0001 in total."""
        return self.cost * min(n, self.life_months) // self.life_months

    def months_done(self, m: int) -> int:
        """Months depreciated by the end of history month m."""
        if self.start is None:
            return self.done_at_open + m + 1
        return m - self.start + 1 if m >= self.start else 0


def _capex_split(params: Params) -> dict:
    """CAP-10: the new-store capex split between store assets and IT."""
    it = 70_000.0
    return {STORE_ASSETS: params.value("SE-14") - it, IT_ASSETS: it}


def _months_to_open(d: date, open_month: pd.Period) -> int:
    """Calendar months from d's month to the month before the history, inclusive (full-month convention)."""
    p = pd.Period(d, freq="M")
    return max(0, (open_month - p).n + 1)


def capital(params: Params, tables: dict, traffic: pd.DataFrame, months: pd.DataFrame, days: list):
    """Capital projects by fiscal month and the asset vintages (CAP-09 to CAP-11).

    Returns (projects, vintages, transfers): projects is one row per project-month of spend; vintages
    covers the modelled opening fixed assets and every in-history in-service event; transfers maps each
    history month to the CIP amount entering service in it."""
    hist_start = days[0]
    keys = list(months.key)
    hist_keys = sorted(set(months.key[(months.start >= hist_start) & (months.end <= days[-1])]))
    hk = {k: i for i, k in enumerate(hist_keys)}
    life = {STORE_ASSETS: int(params.value("CO-07") * 12), IT_ASSETS: int(params.value("CO-08") * 12)}
    split = _capex_split(params)
    # before the history, depreciation counts calendar months up to the one before the history's first
    # calendar month (January 2024); spending on the few days before the history in its first month
    # (1-3 February 2024) is folded into that month
    last_pre = pd.Period(hist_start, freq="M") - 1
    vint, projects = [], []
    cip_open = 0
    transfers = {k: 0 for k in hist_keys}
    year_cost = params.value("CO-06")

    def add_vintage(cls, cost_v, in_service: date):
        k = _month_index(months, in_service) if in_service >= hist_start else None
        if in_service < hist_start:
            vint.append(Vintage(cls, int(cost_v), life[cls], _months_to_open(in_service, last_pre), None))
        elif k is not None and keys[k] in hk:
            vint.append(Vintage(cls, int(cost_v), life[cls], 0, hk[keys[k]]))
            transfers[keys[k]] += int(cost_v)

    for _, s in tables["dim_store"].sort_values("store_id").iterrows():
        open_d = date.fromisoformat(s.open_date)
        # new store (CAP-09): half in each of the two fiscal months before the opening month
        k_open = _month_index(months, open_d)
        half = int(to_v(params.value("SE-14") / 2))
        spend_months = () if k_open is None or k_open < 2 else (k_open - 2, k_open - 1)
        for j, kk in enumerate(spend_months):
            spend = half if j == 0 else int(to_v(params.value("SE-14"))) - half
            if months.start.iat[kk] < hist_start:
                if open_d >= hist_start:
                    cip_open += spend                       # spent before the history, in service during it
            elif keys[kk] in hk:
                projects.append({"project_id": f"NEW-{s.store_id}", "project_type": "new store", "store_id": s.store_id,
                                 "key": keys[kk], "spend": spend, "in_service_date": open_d})
        for cls, amount in split.items():
            add_vintage(cls, to_v(amount), open_d)
        # remodels before the history (CAP-11): one at each lease renewal, in service on the renewal date
        for i in range(int(s.lease_renewals_taken)):
            ren = _add_years(open_d, FIRST_LEASE_YEARS + RENEWAL_YEARS * i)
            if ren < hist_start:
                add_vintage(STORE_ASSETS, to_v(params.value("SE-18")), ren)
        # remodels in the history (CAP-09): spent in the month the 7-day closure begins, in service on reopening
        reopen = str(s.remodel_reopen_date)
        if reopen not in ("", "nan", "None"):
            r = date.fromisoformat(reopen)
            k_spend = _month_index(months, r - timedelta(days=7))
            if keys[k_spend] in hk:
                projects.append({"project_id": f"REM-{s.store_id}", "project_type": "remodel", "store_id": s.store_id,
                                 "key": keys[k_spend], "spend": int(to_v(params.value("SE-18"))), "in_service_date": r})
                add_vintage(STORE_ASSETS, to_v(params.value("SE-18")), r)
        # maintenance before the history (CAP-11): CO-06 a year from opening, by calendar month
        if open_d < hist_start:
            pre = pd.Series(pd.date_range(open_d, hist_start - timedelta(days=1), freq="D").to_period("M"))
            pre = pre.where(pre <= last_pre, last_pre)
            for p, n in pre.value_counts().sort_index().items():
                total = int(to_v(year_cost * n / STORE_YEAR_DAYS))
                for cls, amt in _halves(total).items():
                    vint.append(Vintage(cls, amt, life[cls], _months_to_open(p.to_timestamp().date(), last_pre), None))

    # maintenance in the history (CAP-09): CO-06 a year for each trading store, by fiscal month and store
    t = traffic.assign(key=traffic.date.map(dict(zip(days, _day_keys(months, days)))))
    for (sid, key), n in t.groupby(["store_id", "key"]).size().items():
        total = int(to_v(year_cost * n / STORE_YEAR_DAYS))
        projects.append({"project_id": f"MNT-{sid}", "project_type": "maintenance", "store_id": sid, "key": int(key),
                         "spend": total, "in_service_date": None})
        for cls, amt in _halves(total).items():
            vint.append(Vintage(cls, amt, life[cls], 0, hk[int(key)]))
            transfers[int(key)] += amt
    proj = pd.DataFrame(projects).sort_values(["key", "project_type", "project_id"]).reset_index(drop=True)
    return proj, vint, transfers, cip_open


def _halves(total: int) -> dict:
    """CAP-10: maintenance is half store assets, half IT."""
    return {STORE_ASSETS: total // 2, IT_ASSETS: total - total // 2}


def _day_keys(months: pd.DataFrame, days: list) -> np.ndarray:
    starts = months.start.to_numpy()
    return months.key.to_numpy()[np.searchsorted(starts, np.array(days), side="right") - 1]


# ---------------------------------------------------------------- 4. purchases and payables

def purchase_flows(params: Params, ctx, ledger: dict, purchases: pd.DataFrame, days: list) -> dict:
    """WC-09, WC-10, CAP-17: daily cash and accrual arrays for purchases, and the opening positions.

    Each order line shipped in the history is valued exactly as the ledger values it (units x landed
    unit cost on the shipment day, $0.0001). Imports split that value into the supplier part at the
    shipment month's rate and the freight-and-duty part; the supplier part is paid as a deposit at the
    order month's rate and a balance at the shipment month's rate, and the FX gain is what reconciles
    them, so inventory, deposits, payables and the gain tie exactly."""
    n = len(days)
    hist_start, hist_end = days[0], days[-1]
    di = {d: i for i, d in enumerate(days)}
    terms = int(params.value("WC-01"))
    dep_share, bal_share = params.value("WC-02") / 100, params.value("WC-03") / 100
    jan_rate = ctx.fx[min(ctx.fx)]                            # CAP-17: the earliest rate in the source file
    items = ctx.items.reset_index(drop=True)
    col = {p: j for j, p in enumerate(items.product_id)}
    f_rate = items.inbound_freight_rate.astype(float).to_numpy()
    d_rate = items.duty_tariff_rate.astype(float).to_numpy()

    z = lambda: np.zeros(n, dtype=np.int64)
    out = {k: z() for k in ("supplier_payable_add", "supplier_paid", "deposit_paid", "deposit_applied",
                            "balance_paid", "fx_gain", "freight_payable_add", "freight_paid", "owned_value")}
    opening = {"deposits": 0, "supplier_payables": 0, "freight_payables": 0, "start_up_domestic_payables": 0}

    def pay(arr, d, amount):
        """Book a payment on day d, or leave it in the closing balance if d is after the history."""
        if d <= hist_end:
            arr[di[d]] += amount

    for r in purchases.itertuples(index=False):
        j = col[r.product_id]
        units = int(r.units)
        if units == 0:
            continue
        ship, arr_d, order = r.ship_date, r.arrival_date, r.order_date
        due = arr_d + timedelta(days=terms)
        if ship < hist_start:
            # owned before the history at the opening cost row (IN-17); only what is still due is opening
            value = units * int(ctx.base_landed[j])
            if not r.imported:
                if due >= hist_start:
                    opening["supplier_payables"] += value
                    pay(out["supplier_paid"], due, value)
            else:
                freight = int(np.floor(value * (f_rate[j] + d_rate[j]) / (1 + f_rate[j] + d_rate[j]) + 0.5))
                if due >= hist_start:
                    opening["freight_payables"] += freight
                    pay(out["freight_paid"], due, freight)
            continue
        if ship <= hist_end:
            value = units * int(ctx.landed[ctx.ext.index(ship), j])
            out["owned_value"][di[ship]] += value
        else:
            value = None                                      # owned after the history
        if not r.imported:
            if value is not None:
                out["supplier_payable_add"][di[ship]] += value
                pay(out["supplier_paid"], due, value)
            continue
        order_rate = jan_rate if np.isnan(r.order_rate) else r.order_rate
        deposit = int(to_v(dep_share * r.supplier_value * order_rate))
        if order < hist_start:
            opening["deposits"] += deposit                    # CAP-17: placed before the history, January 2024 rate
        else:
            pay(out["deposit_paid"], order, deposit)
        if value is None:
            continue
        supplier_part = int(to_v(r.supplier_value * r.ship_rate))
        balance = int(to_v(bal_share * r.supplier_value * r.ship_rate))
        k = di[ship]
        out["deposit_applied"][k] += deposit
        out["balance_paid"][k] += balance
        out["fx_gain"][k] += supplier_part - deposit - balance
        freight = value - supplier_part
        out["freight_payable_add"][k] += freight
        pay(out["freight_paid"], due, freight)

    # emergency receipts (R4): domestic terms, due WC-01 days after delivery
    em = ledger["emergency_value"].sum(axis=1).astype(np.int64)
    out["owned_value"] += em
    out["supplier_payable_add"] += em
    for t in np.nonzero(em)[0]:
        pay(out["supplier_paid"], days[t] + timedelta(days=terms), int(em[t]))

    # opening domestic payables (CAP-17): the ledger holds no domestic deliveries before the history, so four
    # weekly deliveries are assumed on the four Sundays before it, each a quarter of the public start-up forecast
    # (F4) of domestic non-seasonal net units for the 28 days before the history, at the opening cost row.
    # Only the public plan and prior management knowledge enter: no generated sales.
    from .inventory import Forecaster
    fc = Forecaster(ctx, np.zeros((1, len(items))))
    a, b = hist_start - timedelta(days=28), hist_start - timedelta(days=1)
    units, method = fc.regular(hist_start, a, b)
    assert method == "F4"
    domestic = items.import_flag.astype(int).to_numpy() != 1
    weekly = int(np.floor((units * domestic * ctx.base_landed.astype(float)).sum() / 4 + 0.5))
    for wk in (4, 3, 2, 1):
        d = hist_start - timedelta(weeks=wk)
        if d + timedelta(days=terms) >= hist_start:
            opening["supplier_payables"] += weekly
            opening["start_up_domestic_payables"] += weekly
            pay(out["supplier_paid"], d + timedelta(days=terms), weekly)
    return {"daily": out, "opening": opening}


# ---------------------------------------------------------------- 5. the month

def generate_finance(cfg, params: Params, tables: dict, traffic: pd.DataFrame, sales: dict, inv: dict) -> dict:
    ctx, ledger = inv["context"], inv["ledger"]
    days = list(ctx.days)
    months_all = ctx.months
    hist_keys = [m["key"] for m in ledger["months"]]
    months = months_all[months_all.key.isin(hist_keys)].reset_index(drop=True)
    day_key = np.asarray(ctx.month_of_day)

    sc = store_costs(cfg, params, tables, traffic, sales, days)
    sc["key"] = sc.date.map(dict(zip(days, day_key)))
    net_units_month = sc.groupby("key").net_units.sum()
    cc = company_costs(cfg, params, months, net_units_month, tables["dim_date"])
    po = pre_opening(params, tables, months_all)
    po_hist = po[po.key.isin(hist_keys)]
    projects, vintages, transfers, cip_open = capital(params, tables, traffic, months_all, days)
    pf = purchase_flows(params, ctx, ledger, inv["purchases"], days)
    pfd = {k: pd.Series(v).groupby(day_key).sum() for k, v in pf["daily"].items()}

    # the ledger's receipts must equal the value of the goods taking ownership each month, exactly
    rec = {m["key"]: int(m["rec_v"].sum()) for m in ledger["months"]}
    for k in hist_keys:
        if rec[k] != int(pfd["owned_value"].get(k, 0)):
            raise AssertionError(f"Receipts in {k} do not match the purchase records")

    prime = prime_daily(cfg.calibration_sources, days)
    rate_sum = pd.Series((prime + params.value("CAP-04")) / 100 / INTEREST_DAY_BASIS).groupby(day_key).sum()
    tax_rate = params.value("CO-09") / 100
    floor_cash, limit = int(to_v(params.value("CAP-08"))), int(to_v(params.value("CAP-03")))
    min_liquidity = int(to_v(params.value("CAP-07")))
    repay = int(to_v(params.value("CAP-01") * params.value("CAP-02") / 100 / 4))
    cushion = params.value("CAP-06")

    # ---- opening position at 2024-02-04 (CAP-17)
    term = int(to_v(params.value("CAP-01"))) - repay * _repayments_before(tables["dim_date"], days[0])
    opening_fa = {c: [0, 0] for c in (STORE_ASSETS, IT_ASSETS)}
    for v in vintages:
        if v.start is None and v.done_at_open < v.life_months:   # fully depreciated assets are already retired
            opening_fa[v.asset_class][0] += v.cost
            opening_fa[v.asset_class][1] += v.schedule(v.done_at_open)
    bal = {"cash": floor_cash, "inventory": int(ledger["months"][0]["open_v"].sum()),
           "deposits": pf["opening"]["deposits"], "cip": cip_open,
           "cost_store": opening_fa[STORE_ASSETS][0], "cost_it": opening_fa[IT_ASSETS][0],
           "accum_store": opening_fa[STORE_ASSETS][1], "accum_it": opening_fa[IT_ASSETS][1],
           "supplier_payables": pf["opening"]["supplier_payables"], "freight_payables": pf["opening"]["freight_payables"],
           "revolver": 0, "term_loan": term}
    bal["equity"] = _assets(bal) - _liabilities(bal)            # set once: the only balancing figure
    opening_row = {"row_type": "opening position", **bal}

    store_m = sc.groupby(["key"])[["labour", "occupancy", "other_store", "net_sales"]].sum()
    sales_m = _sales_by_store_month(sc, sales)
    inv_m = _inventory_by_month(ctx, ledger)
    rows, pnl_rows = [], []
    ytd_pbt, ytd_tax, ebitda_hist = 0, 0, []
    active = [v for v in vintages if not (v.start is None and v.done_at_open >= v.life_months)]
    for i, k in enumerate(hist_keys):
        fy, fm = k // 100, k % 100
        if fm == 1:
            ytd_pbt, ytd_tax = 0, 0
        g = lambda s: int(s.get(k, 0))
        o = dict(bal)
        # P&L
        ns = int(store_m.net_sales[k])
        im = inv_m.loc[k]
        cogs = int(im.lcus + im.shrink + im.write_downs - im.rebates)
        labour, occ, other = int(store_m.labour[k]), int(store_m.occupancy[k]), int(store_m.other_store[k])
        c = cc.loc[k]
        dist = int(c.dist_fixed + c.dist_variable)
        ebitda = ns - cogs - labour - occ - other - dist - int(c.marketing) - int(c.head_office)
        preopen = int(po_hist[po_hist.key == k].amount.sum())
        dep = {STORE_ASSETS: 0, IT_ASSETS: 0}
        retire = {STORE_ASSETS: [0, 0], IT_ASSETS: [0, 0]}
        keep = []
        for v in active:
            n_done = v.months_done(i)
            if n_done <= 0:
                keep.append(v)
                continue
            dep[v.asset_class] += v.schedule(n_done) - v.schedule(n_done - 1)
            if n_done >= v.life_months:
                retire[v.asset_class][0] += v.cost
                retire[v.asset_class][1] += v.cost
            else:
                keep.append(v)
        active = keep
        depreciation = dep[STORE_ASSETS] + dep[IT_ASSETS]
        operating = ebitda - preopen - depreciation
        interest_term = int(np.floor(o["term_loan"] * rate_sum[k] + 0.5))
        interest_rev = int(np.floor(o["revolver"] * rate_sum[k] + 0.5))
        fx_gain = g(pfd["fx_gain"])
        pbt = operating - interest_term - interest_rev + fx_gain
        ytd_pbt += pbt
        tax = int(np.floor(tax_rate * max(0, ytd_pbt) + 0.5)) - ytd_tax
        ytd_tax += tax
        net_income = pbt - tax

        # cash (direct method)
        cash_in_sales, rebates = ns, int(im.rebates)
        paid = {"supplier_payments": g(pfd["supplier_paid"]), "import_deposits": g(pfd["deposit_paid"]),
                "import_balances": g(pfd["balance_paid"]), "freight_duty_payments": g(pfd["freight_paid"]),
                "labour_paid": labour, "occupancy_paid": occ, "other_store_costs_paid": other,
                "distribution_paid": dist, "marketing_paid": int(c.marketing), "head_office_paid": int(c.head_office),
                "pre_opening_paid": preopen, "interest_paid": interest_term + interest_rev}
        tax_paid, tax_reversal = max(tax, 0), max(-tax, 0)
        operating_cf = cash_in_sales + rebates - sum(paid.values()) - tax_paid + tax_reversal
        capex = int(projects[projects.key == k].spend.sum())
        term_repaid = min(repay, o["term_loan"]) if fm in QUARTER_END_MONTHS else 0
        distributions = int(to_v(params.value("CAP-16")))
        cash = o["cash"] + operating_cf - capex - term_repaid - distributions
        # revolver (CAP-14)
        draw = min(max(floor_cash - cash, 0), limit - o["revolver"])
        rev_repaid = min(max(cash - floor_cash, 0), o["revolver"])
        cash += draw - rev_repaid

        # balance sheet
        bal["cash"] = cash
        bal["inventory"] = int(im.closing)
        bal["deposits"] = o["deposits"] + g(pfd["deposit_paid"]) - g(pfd["deposit_applied"])
        bal["supplier_payables"] = o["supplier_payables"] + g(pfd["supplier_payable_add"]) - g(pfd["supplier_paid"])
        bal["freight_payables"] = o["freight_payables"] + g(pfd["freight_payable_add"]) - g(pfd["freight_paid"])
        bal["cip"] = o["cip"] + capex - transfers[k]
        new_store = sum(v.cost for v in vintages if v.start == i and v.asset_class == STORE_ASSETS)
        new_it = sum(v.cost for v in vintages if v.start == i and v.asset_class == IT_ASSETS)
        bal["cost_store"] = o["cost_store"] + new_store - retire[STORE_ASSETS][0]
        bal["cost_it"] = o["cost_it"] + new_it - retire[IT_ASSETS][0]
        bal["accum_store"] = o["accum_store"] + dep[STORE_ASSETS] - retire[STORE_ASSETS][1]
        bal["accum_it"] = o["accum_it"] + dep[IT_ASSETS] - retire[IT_ASSETS][1]
        bal["revolver"] = o["revolver"] + draw - rev_repaid
        bal["term_loan"] = o["term_loan"] - term_repaid
        bal["equity"] = o["equity"] + net_income - distributions - int(im.cost_rounding)
        gap = _assets(bal) - _liabilities(bal) - bal["equity"]
        if gap != 0:
            raise AssertionError(f"Balance sheet does not balance in {k}: {gap / SCALE:.4f}")

        # covenant (CAP-15)
        ebitda_hist.append(ebitda)
        ltm = sum(ebitda_hist[-12:]) if len(ebitda_hist) >= 12 else None
        net_debt = bal["term_loan"] + bal["revolver"] - bal["cash"]
        leverage = net_debt / ltm if (ltm is not None and ltm > 0) else None
        monitored = k >= COVENANT_FROM
        cov_max = covenant_in_force(params, k)
        headroom_policy = cov_max - cushion
        tested = monitored and fm in QUARTER_END_MONTHS
        if not monitored:
            status = "not yet monitored"
        elif ltm <= 0:
            status = "failed: covenant EBITDA not positive, lender review"
        else:
            status = "pass" if leverage <= cov_max else "breach"
        liquidity = bal["cash"] + limit - bal["revolver"]

        rows.append({"row_type": "month", "key": k, **{f"open_{x}": y for x, y in o.items()}, **bal,
                     "net_sales": ns, "cost_of_goods": cogs, "store_labour": labour, "occupancy": occ,
                     "other_store_costs": other, "distribution": dist, "marketing": int(c.marketing),
                     "head_office": int(c.head_office), "adjusted_ebitda": ebitda, "pre_opening": preopen,
                     "depreciation": depreciation, "depreciation_store": dep[STORE_ASSETS], "depreciation_it": dep[IT_ASSETS],
                     "operating_income": operating, "interest_term": interest_term, "interest_revolver": interest_rev,
                     "fx_gain": fx_gain, "pre_tax_income": pbt, "income_tax": tax, "net_income": net_income,
                     "cost_rounding": int(im.cost_rounding), "receipts_from_sales": cash_in_sales,
                     "supplier_rebates_received": rebates, **paid, "tax_paid": tax_paid, "tax_reversal": tax_reversal,
                     "operating_cash_flow": operating_cf, "capex_paid": capex, "term_loan_repaid": term_repaid,
                     "revolver_drawn": draw, "revolver_repaid": rev_repaid, "distributions": distributions,
                     "transferred_to_service": transfers[k], "retired_store": retire[STORE_ASSETS][0],
                     "retired_it": retire[IT_ASSETS][0],
                     "ltm_covenant_ebitda": ltm, "net_debt": net_debt, "leverage": leverage,
                     "covenant_test_month": int(tested), "covenant_status": status, "covenant_max": cov_max,
                     "headroom": (cov_max - leverage) if leverage is not None else None,
                     "internal_policy_met": (None if not monitored else int(leverage is not None and leverage <= headroom_policy)),
                     "liquidity": liquidity, "liquidity_shortfall": int(liquidity < min_liquidity),
                     "cash_floor_shortfall": int(bal["cash"] < floor_cash)})
    month_frame = pd.DataFrame(rows)
    return {"store_days": sc, "company_costs": cc, "pre_opening": po_hist, "projects": projects,
            "vintages": vintages, "purchase_flows": pf, "months": month_frame, "opening": opening_row,
            "opening_fixed_assets": opening_fa, "sales_by_store_month": sales_m, "inventory_by_month": inv_m}


# CAP-05, CAP-05a to CAP-05c: each step-down takes effect at a fiscal year-end test (first month it applies)
COVENANT_STEPS = ((202512, "CAP-05a"), (202612, "CAP-05b"), (202712, "CAP-05c"), (202812, "CAP-05"))


def covenant_in_force(params: Params, key: int) -> float:
    """The leverage covenant in force in fiscal month key (YYYYMM)."""
    pid = [p for start, p in COVENANT_STEPS if key >= start]
    return params.value(pid[-1] if pid else COVENANT_STEPS[0][1])


def _assets(b: dict) -> int:
    return (b["cash"] + b["inventory"] + b["deposits"] + b["cip"]
            + b["cost_store"] - b["accum_store"] + b["cost_it"] - b["accum_it"])


def _liabilities(b: dict) -> int:
    return b["supplier_payables"] + b["freight_payables"] + b["revolver"] + b["term_loan"]


def _repayments_before(dim_date: pd.DataFrame, hist_start: date) -> int:
    """CAP-12: quarterly repayments from Q4 FY2023 to the last quarter end before the history."""
    from .calendar import fiscal_year_end
    n = 0
    for fy in range(2023, hist_start.year + 1):
        for q in (4,) if fy == 2023 else (1, 2, 3, 4):
            end = fiscal_year_end(fy) if q == 4 else _quarter_end(fy, q)
            if end < hist_start:
                n += 1
    return n


def _quarter_end(fy: int, q: int) -> date:
    from .calendar import fiscal_year_start
    return fiscal_year_start(fy) + timedelta(weeks=13 * q) - timedelta(days=1)


def _sales_by_store_month(sc: pd.DataFrame, sales: dict) -> pd.DataFrame:
    cents = {k: sales[k].astype(np.int64).sum(axis=1) * 100 for k in ("gross", "discount", "markdown", "returns")}
    d = pd.DataFrame({"store_id": sc.store_id, "key": sc.key, **cents})
    return d.groupby(["store_id", "key"]).sum()


def _inventory_by_month(ctx, ledger: dict) -> pd.DataFrame:
    """Company inventory lines by month, with rebates rounded by category exactly as in fact_inventory_month."""
    cat = ctx.items.category.to_numpy()
    rows = []
    for m in ledger["months"]:
        r = {"key": m["key"], "lcus": 0, "shrink": 0, "write_downs": 0, "rebates": 0,
             "cost_rounding": int(m["round_v"].sum()), "closing": int(m["close_v"].sum())}
        for c in pd.unique(cat):
            kk = cat == c
            l, s, w = int(m["cogs_v"][kk].sum()), int(m["shrink_v"][kk].sum()), int(m["wo_v"][kk].sum())
            r["lcus"] += l; r["shrink"] += s; r["write_downs"] += w
            r["rebates"] += int(np.floor((l + s + w) * ctx.rebate_rate + 0.5))
        rows.append(r)
    return pd.DataFrame(rows).set_index("key")


# ---------------------------------------------------------------- the published tables

def _fy_fm(key) -> tuple[int, int]:
    return int(key) // 100, int(key) % 100


def publish_finance(r: dict, tables: dict, scenario_id: str = "ACT") -> dict:
    """fact_store_cost_month, fact_company_cost_month, fact_capex_month, fact_pnl_month, fact_cash_debt_month."""
    sd = r["store_days"]
    g = sd.groupby(["store_id", "key"])[["hours", "labour", "occupancy", "other_store"]].sum().reset_index()
    rows = []
    for x in g.itertuples(index=False):
        fy, fm = _fy_fm(x.key)
        base = {"scenario_id": scenario_id, "fiscal_year": fy, "fiscal_month": fm, "store_id": x.store_id}
        rows.append({**base, "account_id": "6000", "labour_hours": f"{x.hours:.4f}",
                     "wage_rate": f"{x.labour / SCALE / x.hours:.4f}" if x.hours > 0 else "", "amount": fmt(x.labour)})
        rows.append({**base, "account_id": "6100", "labour_hours": "", "wage_rate": "", "amount": fmt(x.occupancy)})
        rows.append({**base, "account_id": "6200", "labour_hours": "", "wage_rate": "", "amount": fmt(x.other_store)})
    store_cost = pd.DataFrame(rows).sort_values(["store_id", "fiscal_year", "fiscal_month", "account_id"]).reset_index(drop=True)

    rows = []
    for k, c in r["company_costs"].iterrows():
        fy, fm = _fy_fm(k)
        base = {"scenario_id": scenario_id, "fiscal_year": fy, "fiscal_month": fm}
        rows += [{**base, "cost_centre_id": "DC", "account_id": "7000", "component": "fixed", "amount": fmt(c.dist_fixed)},
                 {**base, "cost_centre_id": "DC", "account_id": "7000", "component": "per net unit", "amount": fmt(c.dist_variable)},
                 {**base, "cost_centre_id": "MARKETING", "account_id": "7100", "component": "budget", "amount": fmt(c.marketing)},
                 {**base, "cost_centre_id": "HEAD_OFFICE", "account_id": "7200", "component": "fixed", "amount": fmt(c.head_office)}]
    for x in r["pre_opening"].itertuples(index=False):
        fy, fm = _fy_fm(x.key)
        rows.append({"scenario_id": scenario_id, "fiscal_year": fy, "fiscal_month": fm, "cost_centre_id": x.store_id,
                     "account_id": "8000", "component": "pre-opening", "amount": fmt(x.amount)})
    company_cost = pd.DataFrame(rows).sort_values(["fiscal_year", "fiscal_month", "account_id", "cost_centre_id", "component"]).reset_index(drop=True)

    p = r["projects"].copy()
    capex = pd.DataFrame({"scenario_id": scenario_id, "project_id": p.project_id, "project_type": p.project_type,
                          "store_id": p.store_id, "fiscal_year": p.key // 100, "fiscal_month": p.key % 100,
                          "spend": p.spend.map(fmt),
                          "in_service_date": p.in_service_date.map(lambda d: d.isoformat() if d is not None and d == d else "")})
    capex = capex.sort_values(["project_id", "fiscal_year", "fiscal_month"]).reset_index(drop=True)

    M = r["months"]
    rows = []
    sm = r["sales_by_store_month"]
    for (sid, k), x in sm.iterrows():
        fy, fm = _fy_fm(k)
        for acc, v in (("4000", x.gross), ("4100", x.discount), ("4200", x.markdown), ("4300", x.returns)):
            rows.append((fy, fm, sid, acc, int(v)))
    for x in g.itertuples(index=False):
        fy, fm = _fy_fm(x.key)
        rows += [(fy, fm, x.store_id, "6000", int(x.labour)), (fy, fm, x.store_id, "6100", int(x.occupancy)),
                 (fy, fm, x.store_id, "6200", int(x.other_store))]
    for x in r["pre_opening"].itertuples(index=False):
        fy, fm = _fy_fm(x.key)
        rows.append((fy, fm, x.store_id, "8000", int(x.amount)))
    inv = r["inventory_by_month"]
    for x in M.itertuples(index=False):
        fy, fm = _fy_fm(x.key)
        i = inv.loc[x.key]
        c = r["company_costs"].loc[x.key]
        rows += [(fy, fm, "COMPANY", "5000", int(i.lcus)), (fy, fm, "COMPANY", "5100", int(i.shrink)),
                 (fy, fm, "COMPANY", "5200", int(i.write_downs)), (fy, fm, "COMPANY", "5300", int(i.rebates)),
                 (fy, fm, "COMPANY", "7000", int(c.dist_fixed + c.dist_variable)),
                 (fy, fm, "COMPANY", "7100", int(c.marketing)), (fy, fm, "COMPANY", "7200", int(c.head_office)),
                 (fy, fm, "COMPANY", "8200", int(x.depreciation)),
                 (fy, fm, "COMPANY", "9000", int(x.interest_term + x.interest_revolver)),
                 (fy, fm, "COMPANY", "9100", int(x.fx_gain)), (fy, fm, "COMPANY", "9200", int(x.income_tax))]
    pnl = pd.DataFrame(rows, columns=["fiscal_year", "fiscal_month", "entity_id", "account_id", "amount"])
    pnl.insert(0, "scenario_id", scenario_id)
    pnl["amount"] = pnl.amount.map(fmt)
    pnl = pnl.sort_values(["fiscal_year", "fiscal_month", "entity_id", "account_id"]).reset_index(drop=True)

    cash_debt = _cash_debt_table(r, scenario_id)
    return {"fact_store_cost_month": store_cost, "fact_company_cost_month": company_cost, "fact_capex_month": capex,
            "fact_pnl_month": pnl, "fact_cash_debt_month": cash_debt}


BALANCE_COLUMNS = [("cash", "cash"), ("inventory", "inventory"), ("deposits", "supplier_deposits"),
                   ("cip", "construction_in_progress"), ("cost_store", "fixed_assets_cost_store"),
                   ("cost_it", "fixed_assets_cost_it"), ("accum_store", "accumulated_depreciation_store"),
                   ("accum_it", "accumulated_depreciation_it")]
LIABILITY_COLUMNS = [("supplier_payables", "supplier_payables"), ("freight_payables", "freight_duty_payables"),
                     ("revolver", "revolver"), ("term_loan", "term_loan")]
FLOW_COLUMNS = [("net_income", "net_income"), ("distributions", "distributions"), ("cost_rounding", "cost_rounding"),
                ("fx_gain", "fx_transaction_gain"), ("depreciation", "depreciation"),
                ("receipts_from_sales", "receipts_from_sales"), ("supplier_rebates_received", "supplier_rebates_received"),
                ("supplier_payments", "supplier_payments"), ("import_deposits", "import_deposits_paid"),
                ("import_balances", "import_balances_paid"), ("freight_duty_payments", "freight_duty_paid"),
                ("labour_paid", "store_labour_paid"), ("occupancy_paid", "occupancy_paid"),
                ("other_store_costs_paid", "other_store_costs_paid"), ("distribution_paid", "distribution_paid"),
                ("marketing_paid", "marketing_paid"), ("head_office_paid", "head_office_paid"),
                ("pre_opening_paid", "pre_opening_paid"), ("interest_paid", "interest_paid"), ("tax_paid", "tax_paid"),
                ("tax_reversal", "tax_reversal_received"), ("operating_cash_flow", "operating_cash_flow"),
                ("capex_paid", "capex_paid"), ("term_loan_repaid", "term_loan_repaid"),
                ("revolver_drawn", "revolver_drawn"), ("revolver_repaid", "revolver_repaid"),
                ("distributions", "distributions_paid")]


def _cash_debt_table(r: dict, scenario_id: str) -> pd.DataFrame:
    def balances(b: dict) -> dict:
        out = {name: fmt(b[k]) for k, name in BALANCE_COLUMNS}
        nfa = b["cost_store"] - b["accum_store"] + b["cost_it"] - b["accum_it"]
        out["net_fixed_assets"] = fmt(nfa)
        out["total_assets"] = fmt(_assets(b))
        out.update({name: fmt(b[k]) for k, name in LIABILITY_COLUMNS})
        out["total_liabilities"] = fmt(_liabilities(b))
        out["equity"] = fmt(b["equity"])
        return out

    o = r["opening"]
    rows = [{"scenario_id": scenario_id, "fiscal_year": 2024, "fiscal_month": 12, "row_type": "opening position",
             **balances(o)}]
    for x in r["months"].to_dict("records"):
        fy, fm = _fy_fm(x["key"])
        row = {"scenario_id": scenario_id, "fiscal_year": fy, "fiscal_month": fm, "row_type": "month", **balances(x)}
        row.update({name: fmt(x[k]) for k, name in FLOW_COLUMNS})
        row["net_cash_flow"] = fmt(x["cash"] - x["open_cash"])
        row["ltm_covenant_ebitda"] = "" if x["ltm_covenant_ebitda"] is None or x["ltm_covenant_ebitda"] != x["ltm_covenant_ebitda"] else fmt(x["ltm_covenant_ebitda"])
        row["net_debt"] = fmt(x["net_debt"])
        lev = x["leverage"]
        row["leverage"] = "" if lev is None or lev != lev else f"{lev:.4f}"
        row["covenant_test_month"] = int(x["covenant_test_month"])
        row["covenant_status"] = x["covenant_status"]
        row["covenant_max"] = f"{x['covenant_max']:.2f}"
        hr = x["headroom"]
        row["headroom"] = "" if hr is None or hr != hr else f"{hr:.4f}"
        ip = x["internal_policy_met"]
        row["internal_policy_met"] = "" if ip is None or ip != ip else int(ip)
        row["liquidity"] = fmt(x["liquidity"])
        row["liquidity_shortfall"] = int(x["liquidity_shortfall"])
        row["cash_floor_shortfall"] = int(x["cash_floor_shortfall"])
        rows.append(row)
    d = pd.DataFrame(rows)
    for c in ("covenant_test_month", "internal_policy_met", "liquidity_shortfall", "cash_floor_shortfall"):
        d[c] = pd.to_numeric(d[c].replace("", np.nan)).astype("Int64")
    return d
