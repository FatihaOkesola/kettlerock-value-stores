"""Milestone 8: the release gate (specification section 20).

Every check reads the staged canonical CSVs, the files that would be published, not the engine's in-memory
tables; the few checks that need detail the dataset does not publish (daily labour, the item ledger, the firewall
rebuild, the band measures) use the in-memory results of the same build. Results go to release_checks.csv:

- hard: a failure rejects the dataset. The build then writes no manifest and does not replace the previous
  output; the failed report is kept beside it for diagnosis.
- band: the real world's measure against its band (filing ranges for inventory; the 5th to 95th percentile of
  the 100 test seeds for costs and leverage). Reported as inside or outside, never a failure.
- control total: totals the PostgreSQL loader must reproduce.
- metadata: the commit, engine version, source hash and dataset hash the report belongs to.

Amounts are compared as whole numbers of their smallest unit (cents or $0.0001), so every tie is exact.
"""
from __future__ import annotations

import io
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from .outputs import ORIGIN_TAGS, DATA_TYPES, sha256_file

HARD, BAND, CONTROL, META = "hard", "band", "control total", "metadata"
REPORT = "release_checks"
CASH_FLOOR_CENTS = 2_000_000 * 100


class Report:
    def __init__(self):
        self.rows: list[dict] = []

    def add(self, check_id, check_class, section, description, value, tolerance, result, table=None, scenario=None):
        if any(r["check_id"] == check_id for r in self.rows):
            raise ValueError(f"duplicate check id {check_id}")
        self.rows.append({"check_id": check_id, "check_class": check_class, "spec_section": section,
                          "table_name": table or "", "scenario_id": scenario or "", "description": description,
                          "value": "" if value is None else str(value), "tolerance": "" if tolerance is None else str(tolerance),
                          "result": result})

    def hard(self, check_id, section, description, gap, table=None, scenario=None, tolerance=0):
        """A hard check on a measured gap (a number, which must not exceed the tolerance) or a bool."""
        if isinstance(gap, (bool, np.bool_)):
            ok, value, tolerance = bool(gap), "true" if gap else "false", None
        else:
            ok, value = abs(gap) <= tolerance, gap
        self.add(check_id, HARD, section, description, value, tolerance, "pass" if ok else "fail", table, scenario)

    @property
    def failures(self) -> list[dict]:
        return [r for r in self.rows if r["check_class"] in (HARD, META) and r["result"] not in ("pass",)]

    def frame(self, meta: dict) -> pd.DataFrame:
        order = {HARD: 0, BAND: 1, CONTROL: 2, META: 3}

        def natural(cid):
            return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", cid)]
        rows = sorted(self.rows, key=lambda r: (order[r["check_class"]], natural(r["check_id"])))
        d = pd.DataFrame(rows)
        for k in ("dataset_sha256", "engine_version", "git_commit", "engine_source_sha256"):
            d[k] = meta.get(k, "")
        return d


# ------------------------------------------------------------------ helpers on canonical text

def units(s: pd.Series) -> np.ndarray:
    """Fixed-scale decimal text -> whole numbers of its smallest unit (the scale is the dictionary's)."""
    return pd.to_numeric(s.str.replace(".", "", regex=False)).to_numpy(dtype=np.int64)


def ints(s: pd.Series) -> np.ndarray:
    return pd.to_numeric(s).to_numpy(dtype=np.int64)


def max_abs(x) -> int:
    x = np.asarray(x)
    return int(np.abs(x).max()) if len(x) else 0


def load_staged(staging: Path, names) -> dict:
    return {n: pd.read_csv(staging / f"{n}.csv", dtype=str, keep_default_na=False) for n in names}


def _month_of_date(dim_date: pd.DataFrame) -> dict:
    return dict(zip(dim_date.date, ints(dim_date.fiscal_year) * 100 + ints(dim_date.fiscal_month)))


def _week_of_date(dim_date: pd.DataFrame) -> dict:
    return dict(zip(dim_date.date, ints(dim_date.fiscal_year) * 100 + ints(dim_date.fiscal_week)))


# ------------------------------------------------------------------ basket and sales

def check_sales(T: dict, R: Report) -> None:
    sec = "20 Basket and sales"
    tr, cd, iw = T["fact_traffic_day"], T["fact_sales_category_day"], T["fact_sales_item_week"]
    for t, cols in (("fact_traffic_day", ["transactions", "items"]),
                    ("fact_sales_category_day", ["units_sold", "units_returned"]),
                    ("fact_sales_item_week", ["units_sold", "units_returned"])):
        lowest = min(int(ints(T[t][c]).min()) for c in cols)
        R.hard(f"HC-01-{t}", sec, f"Counts ({', '.join(cols)}) are whole numbers and never negative",
               lowest >= 0, t)

    day_units = pd.Series(ints(cd.units_sold)).groupby([cd.store_id, cd.date]).sum()
    tr_items = pd.Series(ints(tr["items"]), index=pd.MultiIndex.from_arrays([tr.store_id, tr.date]))
    gap = day_units.reindex(tr_items.index, fill_value=0) - tr_items
    extra = len(day_units.index.difference(tr_items.index))
    R.hard("HC-02", sec, "Items in fact_traffic_day = category units sold for the store and day",
           max_abs(gap) + extra, "fact_traffic_day")

    for t, x in (("fact_sales_category_day", cd), ("fact_sales_item_week", iw)):
        R.hard(f"HC-03-{t}", sec, "net_units = units_sold - units_returned",
               max_abs(ints(x.units_sold) - ints(x.units_returned) - ints(x.net_units)), t)
        R.hard(f"HC-04-{t}", sec, "gross_sales - discounts - markdowns - returns_value = net_sales (cents)",
               max_abs(units(x.gross_sales) - units(x.discounts) - units(x.markdowns) - units(x.returns_value)
                       - units(x.net_sales)), t)

    # list price: valid while every item has one fixed price point (fact_price_change is empty)
    pc = T["fact_price_change"]
    if len(pc):
        R.hard("HC-05", sec, "Gross sales = units sold x list price point: price changes exist, so this check must "
               "become a price-effective-date check before release", False, "fact_sales_item_week")
    else:
        price = dict(zip(T["dim_product"].product_id, units(T["dim_product"].price_point)))
        expected = ints(iw.units_sold) * iw.product_id.map(price).to_numpy(dtype=np.int64)
        R.hard("HC-05", sec, "Gross sales = units sold x dim_product.price_point for every item-week (valid because "
               "no price point changed: fact_price_change is empty)", max_abs(units(iw.gross_sales) - expected),
               "fact_sales_item_week")

    # item-week sums to category-week
    week = _week_of_date(T["dim_date"])
    cat_of = dict(zip(T["dim_product"].product_id, T["dim_product"].category_id))
    measures = ["units_sold", "units_returned", "net_units", "gross_sales", "discounts", "markdowns",
                "returns_value", "net_sales", "landed_cost_of_units_sold"]
    counts = {"units_sold", "units_returned", "net_units"}

    def numeric(x):
        return pd.DataFrame({m: (ints(x[m]) if m in counts else units(x[m])) for m in measures})
    a = numeric(cd).groupby([cd.store_id.to_numpy(), cd.category_id.to_numpy(), cd.date.map(week).to_numpy()]).sum()
    wk = ints(iw.fiscal_year) * 100 + ints(iw.fiscal_week)
    b = numeric(iw).groupby([iw.store_id.to_numpy(), iw.product_id.map(cat_of).to_numpy(), wk]).sum()
    idx = a.index.union(b.index)
    R.hard("HC-06", sec, "Item-week units, sales and landed cost sum to category-week totals",
           max_abs((a.reindex(idx, fill_value=0) - b.reindex(idx, fill_value=0)).to_numpy()), "fact_sales_item_week")

    nu = ints(iw.net_units)
    asp_null = (iw.average_selling_price == "").to_numpy()
    ok_null = bool(((nu == 0) == asp_null).all())
    has = ~asp_null
    asp = units(iw.average_selling_price[has])                       # $0.0001
    ns = units(iw.net_sales[has]) * 100                              # cents -> $0.0001
    n = nu[has]
    off = int(np.max(np.abs(2 * (asp * n - ns)) - np.abs(n))) if has.any() else 0
    R.hard("HC-07", sec, "average_selling_price = net_sales / net_units to $0.0001, empty exactly when net_units = 0",
           ok_null and off <= 0, "fact_sales_item_week")

    closed = tr.trading_status.str.startswith("closed").to_numpy()
    tx, it = ints(tr.transactions), ints(tr["items"])
    R.hard("HC-08", sec, "Closed days carry zero transactions and items; no items without transactions",
           bool((tx[closed] == 0).all() and (it[closed] == 0).all() and (it[tx == 0] == 0).all()), "fact_traffic_day")

    # one row per store and day, every day from opening (or the start) to the close
    days = T["dim_date"].date
    last = tr.date.max()
    start = tr.date.min()
    span = days[(days >= start) & (days <= last)]
    n_days = tr.groupby("store_id").size()
    opens = dict(zip(T["dim_store"].store_id, T["dim_store"].open_date))
    expected = {s: int(((span >= max(opens[s], start))).sum()) for s in n_days.index}
    dup = int(tr.duplicated(["store_id", "date"]).sum())
    R.hard("HC-09", sec, "fact_traffic_day has one row per store and day from opening (or the start) to the close",
           sum(abs(int(n_days[s]) - expected[s]) for s in n_days.index) + dup, "fact_traffic_day")


# ------------------------------------------------------------------ costs, P&L and inventory

def _pnl(T, scenario="ACT"):
    p = T["fact_pnl_month"]
    p = p[p.scenario_id == scenario]
    return p.assign(key=ints(p.fiscal_year) * 100 + ints(p.fiscal_month), v=units(p.amount))


def check_pnl_and_inventory(T: dict, R: Report) -> None:
    sec = "20 Costs and P&L"
    month = _month_of_date(T["dim_date"])
    p = _pnl(T)
    cd = T["fact_sales_category_day"]
    cdk = cd.date.map(month).to_numpy()
    # net sales lines: store x month, cents -> $0.0001
    for acct, col in (("4000", "gross_sales"), ("4100", "discounts"), ("4200", "markdowns"), ("4300", "returns_value")):
        a = pd.Series(units(cd[col]) * 100).groupby([cd.store_id.to_numpy(), cdk]).sum()
        q = p[p.account_id == acct]
        b = pd.Series(q.v.to_numpy(), index=pd.MultiIndex.from_arrays([q.entity_id, q.key])).groupby(level=[0, 1]).sum()
        idx = a.index.union(b.index)
        R.hard(f"HC-10-{acct}", sec, f"Actual P&L account {acct} = {col} rolled up from fact_sales_category_day by store and month",
               max_abs(a.reindex(idx, fill_value=0) - b.reindex(idx, fill_value=0)), "fact_pnl_month", "ACT")
    sc = T["fact_store_cost_month"]
    a = pd.Series(units(sc.amount)).groupby([sc.store_id.to_numpy(), sc.account_id.to_numpy(),
                                             ints(sc.fiscal_year) * 100 + ints(sc.fiscal_month)]).sum()
    q = p[p.account_id.isin(["6000", "6100", "6200"])]
    b = pd.Series(q.v.to_numpy(), index=pd.MultiIndex.from_arrays([q.entity_id, q.account_id, q.key]))
    idx = a.index.union(b.index)
    R.hard("HC-11", sec, "Actual P&L store costs = fact_store_cost_month by store, account and month",
           max_abs(a.reindex(idx, fill_value=0) - b.reindex(idx, fill_value=0)), "fact_pnl_month", "ACT")
    cc = T["fact_company_cost_month"]
    ent = np.where(cc.account_id == "8000", cc.cost_centre_id, "COMPANY")
    a = pd.Series(units(cc.amount)).groupby([ent, cc.account_id.to_numpy(),
                                             ints(cc.fiscal_year) * 100 + ints(cc.fiscal_month)]).sum()
    q = p[p.account_id.isin(["7000", "7100", "7200", "8000"])]
    b = pd.Series(q.v.to_numpy(), index=pd.MultiIndex.from_arrays([q.entity_id, q.account_id, q.key])).groupby(level=[0, 1, 2]).sum()
    idx = a.index.union(b.index)
    R.hard("HC-12", sec, "Actual P&L company and pre-opening costs = fact_company_cost_month by month",
           max_abs(a.reindex(idx, fill_value=0) - b.reindex(idx, fill_value=0)), "fact_pnl_month", "ACT")
    inv = T["fact_inventory_month"]
    inv = inv[inv.scenario_id == "ACT"]
    ik = ints(inv.fiscal_year) * 100 + ints(inv.fiscal_month)
    for acct, col in (("5000", "landed_cost_of_units_sold"), ("5100", "shrink"), ("5200", "write_downs"),
                      ("5300", "supplier_rebates")):
        a = pd.Series(units(inv[col])).groupby(ik).sum()
        b = p[p.account_id == acct].groupby("key").v.sum()
        idx = a.index.union(b.index)
        R.hard(f"HC-13-{acct}", sec, f"Actual P&L account {acct} = fact_inventory_month {col} by month",
               max_abs(a.reindex(idx, fill_value=0) - b.reindex(idx, fill_value=0)), "fact_pnl_month", "ACT")
    cdm = T["fact_cash_debt_month"]
    cdm = cdm[(cdm.scenario_id == "ACT") & (cdm.row_type == "month")]
    ck = ints(cdm.fiscal_year) * 100 + ints(cdm.fiscal_month)
    for acct, col in (("8200", "depreciation"), ("9100", "fx_transaction_gain")):
        a = pd.Series(units(cdm[col]), index=ck)
        b = p[p.account_id == acct].groupby("key").v.sum().reindex(a.index, fill_value=0)
        R.hard(f"HC-14-{acct}", sec, f"Actual P&L account {acct} = fact_cash_debt_month {col} by month",
               max_abs(a - b), "fact_pnl_month", "ACT")

    sec = "20 Inventory, cash and debt"
    # landed cost of units sold ties across the category-day, item-week and inventory tables, by month
    iw = T["fact_sales_item_week"]
    wk_month = dict(zip(ints(T["dim_date"].fiscal_year) * 100 + ints(T["dim_date"].fiscal_week),
                        ints(T["dim_date"].fiscal_year) * 100 + ints(T["dim_date"].fiscal_month)))
    a = pd.Series(units(cd.landed_cost_of_units_sold)).groupby(cdk).sum()
    b = pd.Series(units(iw.landed_cost_of_units_sold)).groupby(
        pd.Series(ints(iw.fiscal_year) * 100 + ints(iw.fiscal_week)).map(wk_month).to_numpy()).sum()
    c = pd.Series(units(inv.landed_cost_of_units_sold)).groupby(ik).sum()
    idx = a.index.union(b.index).union(c.index)
    a, b, c = (x.reindex(idx, fill_value=0) for x in (a, b, c))
    R.hard("HC-15", sec, "Landed cost of units sold ties across category-day, item-week and inventory tables by month",
           max(max_abs(a - b), max_abs(a - c)), "fact_inventory_month", "ACT")

    allinv = T["fact_inventory_month"]
    v = {c: units(allinv[c]) for c in ["opening_inventory", "receipts", "emergency_receipts", "landed_cost_of_units_sold",
                                      "shrink", "write_downs", "cost_rounding", "closing_inventory", "in_transit",
                                      "supplier_rebates", "cost_of_goods"]}
    R.hard("HC-16", sec, "Inventory roll-forward: opening + receipts - landed cost - shrink - write-downs - cost rounding "
           "= closing, every category and month",
           max_abs(v["opening_inventory"] + v["receipts"] - v["landed_cost_of_units_sold"] - v["shrink"]
                   - v["write_downs"] - v["cost_rounding"] - v["closing_inventory"]), "fact_inventory_month")
    R.hard("HC-17", sec, "Cost of goods = landed cost + shrink + write-downs - supplier rebates",
           max_abs(v["landed_cost_of_units_sold"] + v["shrink"] + v["write_downs"] - v["supplier_rebates"]
                   - v["cost_of_goods"]), "fact_inventory_month")
    key = ints(allinv.fiscal_year) * 100 + ints(allinv.fiscal_month)
    frame = pd.DataFrame({"s": allinv.scenario_id, "c": allinv.category_id, "k": key,
                          "open": v["opening_inventory"], "close": v["closing_inventory"]}).sort_values(["s", "c", "k"])
    prev = frame.groupby(["s", "c"]).close.shift()
    R.hard("HC-18", sec, "Each month's opening inventory = the previous month's closing; closing never negative; "
           "emergency receipts and in-transit within their totals",
           bool((frame.open[prev.notna()] == prev[prev.notna()]).all() and (v["closing_inventory"] >= 0).all()
                and (v["emergency_receipts"] <= v["receipts"]).all() and (v["in_transit"] <= v["closing_inventory"]).all()),
           "fact_inventory_month")


def _round4(n: int, d: int) -> int:
    """net_debt / ltm in $0.0001 units -> leverage in 0.0001 units, rounded half away from zero (as SQL ROUND)."""
    q = (Decimal(n) / Decimal(d)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return int(q * 10000)


def check_cash_and_debt(T: dict, R: Report, revolver_limit_v: int) -> None:
    sec = "20 Inventory, cash and debt"
    cd = T["fact_cash_debt_month"]
    acc = T["dim_account"]
    sign = dict(zip(acc.account_id, ints(acc.sign)))
    for sid in sorted(cd.scenario_id.unique()):
        x = cd[cd.scenario_id == sid].copy()
        x["key"] = ints(x.fiscal_year) * 12 + ints(x.fiscal_month)
        x = x.sort_values("key").reset_index(drop=True)
        u = lambda c: units(x[c])
        bs = u("total_assets") - u("total_liabilities") - u("equity")
        assets = u("cash") + u("inventory") + u("supplier_deposits") + u("construction_in_progress") + u("net_fixed_assets")
        liabs = u("supplier_payables") + u("freight_duty_payables") + u("revolver") + u("term_loan")
        nfa = (u("fixed_assets_cost_store") + u("fixed_assets_cost_it") - u("accumulated_depreciation_store")
               - u("accumulated_depreciation_it") - u("net_fixed_assets"))
        R.hard(f"HC-19-{sid}", sec, "Assets = liabilities + equity every month, with each total equal to its components",
               max(max_abs(bs), max_abs(assets - u("total_assets")), max_abs(liabs - u("total_liabilities")), max_abs(nfa)),
               "fact_cash_debt_month", sid)
        flow = x.row_type != "opening position"
        prev_ok = (x.key.diff() == 1).to_numpy() & flow.to_numpy()
        f = x[prev_ok]
        p = x.shift()[prev_ok]
        fu = lambda c: units(f[c])
        pu = lambda c: units(p[c])
        ncf = (fu("operating_cash_flow") - fu("capex_paid") - fu("term_loan_repaid") + fu("revolver_drawn")
               - fu("revolver_repaid") - fu("distributions_paid") - fu("net_cash_flow"))
        gaps = {
            "cash": pu("cash") + fu("net_cash_flow") - fu("cash"),
            "net cash flow": ncf,
            "equity": pu("equity") + fu("net_income") - fu("distributions") - fu("cost_rounding") - fu("equity"),
            "revolver": pu("revolver") + fu("revolver_drawn") - fu("revolver_repaid") - fu("revolver"),
            "term loan": pu("term_loan") - fu("term_loan_repaid") - fu("term_loan"),
        }
        R.hard(f"HC-20-{sid}", sec, "Cash, net cash flow, equity, revolver and term loan roll forward from the previous month",
               max(max_abs(g) for g in gaps.values()), "fact_cash_debt_month", sid)
        m = x[flow]
        nd = units(m.net_debt)
        lev_gap = max_abs(units(m.term_loan) + units(m.revolver) - units(m.cash) - nd)
        has = (m.leverage != "").to_numpy()
        ltm = units(m.ltm_covenant_ebitda[has]) if has.any() else np.array([], dtype=np.int64)
        lv = units(m.leverage[has]) if has.any() else np.array([], dtype=np.int64)
        recalc = [abs(_round4(int(n), int(d)) - int(l)) for n, d, l in zip(nd[has], ltm, lv)]
        R.hard(f"HC-21-{sid}", sec, "Net debt = term loan + revolver - cash; leverage = net debt / LTM covenant EBITDA "
               "to four decimals", max([lev_gap] + recalc), "fact_cash_debt_month", sid)
        cash = units(m.cash)
        full = units(m.revolver) == revolver_limit_v
        floor_ok = bool(((cash >= CASH_FLOOR_CENTS * 100) | full).all())
        flag_ok = bool((ints(m.cash_floor_shortfall) == (cash < CASH_FLOOR_CENTS * 100)).all())
        R.hard(f"HC-22-{sid}", sec, "Cash is at or above $2M unless the revolver is fully drawn, and the shortfall flag "
               "says so", floor_ok and flag_ok, "fact_cash_debt_month", sid)
        # net income ties to the P&L
        pn = T["fact_pnl_month"]
        pn = pn[pn.scenario_id == sid]
        ni = pd.Series(units(pn.amount) * pn.account_id.map(sign).to_numpy(dtype=np.int64)).groupby(
            (ints(pn.fiscal_year) * 12 + ints(pn.fiscal_month))).sum()
        c_ni = pd.Series(units(m.net_income), index=m.key.to_numpy())
        idx = ni.index.union(c_ni.index)
        R.hard(f"HC-23-{sid}", "20 Planning and documentation", "P&L net income = cash-and-debt net income, every month",
               max_abs(ni.reindex(idx, fill_value=0) - c_ni.reindex(idx, fill_value=0)), "fact_pnl_month", sid)


# ------------------------------------------------------------------ planning and documentation

def check_plans(T: dict, R: Report, keep: dict, cfg, params) -> None:
    from . import plans as P
    sec = "20 Planning and documentation"
    diffs = P.firewall_differences(keep["actuals"], keep["plan_results"], cfg, params)
    for sid, d in diffs.items():
        R.hard(f"HC-24-{sid}", sec, "Firewall: changing everything after the version's cut-offs leaves every output "
               "identical" + ("" if d is None else f" (changed: {d})"), d is None, None, sid)
    scen = T["dim_scenario"]
    for sid in P.GENERATED:
        as_of = P._d(scen.set_index("scenario_id").loc[sid].as_of_date)
        m = P.macro_snapshot(cfg.calibration_sources, as_of)
        chk = P.cpi_annual_check(m, P.cpi_path(m, pd.Period("2029-12", freq="M")))
        gap = float((chk.path_pct - chk.reported_pct).abs().max()) if len(chk) else 0.0
        R.hard(f"HC-25-{sid}", sec, "CPI path averaged by calendar year within 0.5 points of the report's annual "
               "projections", round(gap, 4), "fact_macro_month", sid, tolerance=0.5)

    # long-range plan fixed costs per trading store-day (PV-17)
    r = keep["plan_results"]["LRP_2025"]
    dd = T["dim_date"]
    fy26 = dd[dd.fiscal_year == "2026"].date
    s0, e0 = date.fromisoformat(fy26.min()), date.fromisoformat(fy26.max())
    opens = [date.fromisoformat(o) for o in T["dim_store"].open_date]
    base_days = sum(max(0, (e0 - max(s0, o)).days + 1) for o in opens if o <= e0)
    rep = max(abs(params.value("CO-12b") * base_days - params.value("CO-12a")),
              abs(params.value("CO-10c") * base_days - params.value("CO-10a")))
    cpi = r["cpi"]["Canada"]
    jan = lambda fy: cpi[pd.Period(f"{fy - 1}-01", freq="M")] / cpi[pd.Period("2025-01", freq="M")]
    sdays = r["store_costs"].groupby("key").store_days.sum()
    worst = 0.0
    for k in r["plan_keys"]:
        co = r["company_costs"][k]
        fixed = params.value("CO-10c") * sdays[k] * jan(k // 100)
        worst = max(worst, abs(co["head_office"] - params.value("CO-12b") * sdays[k] * jan(k // 100)),
                    abs(co["dist"] - fixed - params.value("CO-10b") * co["net_units"]))
    R.hard("HC-26", sec, "Long-range plan: per-store-day head office and fixed distribution reproduce the FY2026 "
           "base-world amounts (within $1) and scale with planned trading store-days; per-unit distribution unchanged",
           rep <= 1.0 and worst <= 1e-6, None, "LRP_2025")

    # assumptions and versions
    ra = T["ref_assumptions"]
    sets = set(scen.assumption_set_id[scen.assumption_set_id != ""])
    used = set(ra.assumption_set_id)
    versions = set(scen.scenario_id)
    in_facts = set()
    for t in ("fact_pnl_month", "fact_cash_debt_month", "fact_capex_month", "fact_inventory_month", "fact_driver_plan",
              "fact_macro_month", "fact_store_cost_month", "fact_company_cost_month", "dim_capex_project"):
        in_facts |= set(T[t].scenario_id)
    plan_versions = in_facts - {"ACT"}
    need = {f"AS_{s}" for s in plan_versions}
    R.hard("HC-27", sec, "Every version in the data is in dim_scenario, and every assumption set a generated version "
           "uses exists in ref_assumptions", bool(in_facts <= versions and need <= used and used <= sets),
           "ref_assumptions")
    mm = T["fact_macro_month"]
    authored = set(mm.source_id[mm.value_type == "authored"])
    known = set(params.table.index)
    R.hard("HC-28", sec, "Every authored macro value names a parameter that exists", authored <= known, "fact_macro_month")

    cx, dp = T["fact_capex_month"], T["dim_capex_project"]
    a = pd.Series(units(cx.spend)).groupby([cx.scenario_id.to_numpy(), cx.project_id.to_numpy()]).sum()
    b = pd.Series(units(dp.total_spend), index=pd.MultiIndex.from_arrays([dp.scenario_id, dp.project_id]))
    same_keys = a.index.equals(b.sort_index().index) and not dp.duplicated(["scenario_id", "project_id"]).any()
    R.hard("HC-29", sec, "dim_capex_project has exactly one row per version and project in fact_capex_month, and its "
           "total spend ties", same_keys and max_abs(a - b.reindex(a.index, fill_value=0)) == 0, "dim_capex_project")


def check_dictionary(T: dict, dictionary: pd.DataFrame, published: list, R: Report, sources_ids: set) -> None:
    sec = "16 Lineage and data dictionary"
    problems = []
    for name in published:
        spec = dictionary[dictionary.table_name == name].sort_values("ordinal", key=lambda s: s.astype(int))
        cols = list(T[name].columns) if name in T else None
        if spec.empty:
            problems.append(f"{name}: no dictionary entries")
        elif cols is not None and list(spec.column_name) != cols:
            problems.append(f"{name}: columns differ from the dictionary")
    for t in set(dictionary.table_name) - set(published):
        problems.append(f"{t}: dictionary entries for a table that is not published")
    if not dictionary.origin_tag.isin(list(ORIGIN_TAGS)).all():
        problems.append("origin tag outside R, B, O, A, S, E, D")
    if not dictionary.data_type.isin(list(DATA_TYPES)).all():
        problems.append("unknown data type")
    if (dictionary.duplicated(["table_name", "column_name"])).any():
        problems.append("duplicate entries")
    for r in dictionary.itertuples(index=False):
        if r.origin_tag in ("B", "O"):
            if r.source_id == "row":
                if "source_id" not in set(dictionary[dictionary.table_name == r.table_name].column_name):
                    problems.append(f"{r.table_name}.{r.column_name}: 'row' source without a source_id column")
            elif not r.source_id or not set(r.source_id.split(";")) <= sources_ids:
                problems.append(f"{r.table_name}.{r.column_name}: source_id missing or not in benchmark_sources.csv")
        if r.data_type == "decimal" and not r.scale.isdigit():
            problems.append(f"{r.table_name}.{r.column_name}: decimal without a scale")
        if not r.unit or not r.definition or not r.grain:
            problems.append(f"{r.table_name}.{r.column_name}: unit, grain or definition missing")
    R.hard("HC-30", sec, "Every published column has exactly one dictionary entry with type, scale, nullability, unit, "
           "grain, definition, a valid origin tag and a source for B and O columns"
           + ("" if not problems else f" ({problems[0]}; {len(problems)} problems)"), not problems, "ref_data_dictionary")


# ------------------------------------------------------------------ in-memory detail and bands

def check_detail(keep: dict, R: Report) -> None:
    from . import finance as F
    from . import inventory as INV
    sd = keep["finance"]["store_days"]
    closed = ~sd.status.isin(["open", "reduced_hours"])
    ok = bool((sd.labour.to_numpy() == F.to_v(sd.hours.to_numpy() * sd.hourly_cost.to_numpy())).all()
              and (sd.hours[closed] == 0).all() and (sd.labour[closed] == 0).all())
    R.hard("HC-31", "20 Costs and P&L", "Labour cost = the sum of daily hours x hourly cost; no hours on closed days",
           ok, "fact_store_cost_month", "ACT")
    i = keep["inventory"]
    L = i["ledger"]
    R.hard("HC-32", "20 Inventory, cash and debt", "Item stock on hand is never negative (daily item ledger)",
           int((L["on_hand"] < 0).sum()), "fact_inventory_month", "ACT")
    e = INV.emergency_summary(i["context"], L, 202601)
    R.add("HC-33", HARD, "20 Inventory, cash and debt",
          "Steady-state emergency receipts from FY2026: below 2% of receipts at cost (IN-14) and below 1% of eligible "
          "non-seasonal item-months (IN-15)", f"{e['emergency_share_pct']:.4f}%; {e['item_month_share_pct']:.4f}%",
          "< 2%; < 1%", "pass" if e["emergency_share_pct"] < 2 and e["item_month_share_pct"] < 1 else "fail",
          "fact_inventory_month", "ACT")


def check_bands(keep: dict, tables: dict, sealed_bytes: bytes, engine_root: Path, R: Report) -> None:
    from . import metrics as MET
    f, s, i, r = keep["traffic"], keep["sales"], keep["inventory"], keep["finance"]
    mi = MET.inventory_metrics(tables, f, s, i, sealed_bytes)
    for cid, name, k, lo, hi in [("BD-01", "WC-08 inventory turns, FY2026", "fy2026_turns", 3.8, 4.8),
                                 ("BD-02", "WC-07 pre-holiday inventory build, FY2026", "fy2026_holiday_build", 1.07, 1.31),
                                 ("BD-03", "MP-08 shrink % of sales, FY2026", "fy2026_shrink_pct_sales", 1.3, 1.7),
                                 ("BD-04", "SE-08 gross margin %, FY2026", "fy2026_gross_margin_pct", 40, 42),
                                 ("BD-05", "MP-13 imported share of landed cost %, FY2026", "fy2026_imported_share_pct", 45, 52)]:
        v = mi[k]
        R.add(cid, BAND, "20 Inventory, cash and debt", f"{name}, against the filing range", round(v, 4),
              f"{lo} to {hi}", "inside" if lo <= v <= hi else "outside", "fact_inventory_month", "ACT")
    mf = MET.finance_metrics(tables, f, s, i, r)
    seeds = pd.read_csv(engine_root / "validation" / "finance_seed_validation.csv")
    for cid, name, k in [("BD-06", "Mature-store labour % of sales, FY2026 (authored level 10-11%)", "fy2026_mature_store_labour_pct"),
                         ("BD-07", "Occupancy % of sales, FY2026 (authored level 8-9%)", "fy2026_occupancy_pct"),
                         ("BD-08", "Mature-store contribution % of sales, FY2026 (authored level 18-20%)", "fy2026_mature_store_contribution_pct"),
                         ("BD-09", "Adjusted EBITDA % of sales, FY2026 (authored level about 10%)", "fy2026_adjusted_ebitda_pct"),
                         ("BD-10", "Leverage at Q4 FY2025", "leverage_q4_fy2025"),
                         ("BD-11", "Leverage at Q4 FY2026", "leverage_q4_fy2026"),
                         ("BD-12", "Leverage at Q3 FY2027", "leverage_q3_fy2027")]:
        v = mf[k]
        v = float(v) if v is not None else float("nan")
        lo, hi = np.nanpercentile(seeds[k].astype(float), [5, 95])
        R.add(cid, BAND, "20 Inventory, cash and debt", f"{name}, against the 5th-95th percentile of 100 test seeds",
              round(v, 4), f"{lo:.4f} to {hi:.4f}", "inside" if lo <= v <= hi else "outside", None, "ACT")
    R.add("BD-13", BAND, "20 Inventory, cash and debt", "Covenant tests failed in the actuals (a fact of this world, "
          "never a build failure); 100-seed median shown as the band", mf["covenant_tests_failed"],
          f"median {seeds.covenant_tests_failed.median():g} of {int(seeds.covenant_tests.median())}", "recorded", None, "ACT")


# ------------------------------------------------------------------ published data

def public_paths(cfg, engine_root: Path, staging: Path | None = None, data_staging: Path | None = None) -> list:
    """Every file that is or will become public: the canonical CSVs and the published data (the staged copies during
    a release), the notebooks, the seal commitment, the structure files (the data dictionary included) and the
    validation records. The release gate and the leak test scan the same list."""
    folders = [staging or cfg.output_dir, data_staging or engine_root / "data", engine_root / "notebooks",
               cfg.commitment_dir, cfg.structure_dir, engine_root / "validation"]
    return sorted(p for f in folders if f.exists() for p in f.rglob("*") if p.is_file())


def public_text(path: Path) -> str:
    """A file's content as text. Parquet is compressed, so its values are read back and written out as CSV text."""
    if path.suffix == ".parquet":
        from .publish import parquet_to_frame
        return parquet_to_frame(path).to_csv(index=False)
    return path.read_text(encoding="utf-8", errors="ignore")


def scan_for_leaks(paths: list, sealed_csv_text: str) -> list:
    """Names of the files that hold a sealed parameter ID or a sealed value (written to ten decimal places)."""
    sealed = pd.read_csv(io.StringIO(sealed_csv_text), dtype=str, keep_default_na=False)
    secrets_ = set(sealed.value[sealed.value.str.fullmatch(r"-?\d+\.\d{10}")])
    ids = set(sealed.sealed_parameter_id)
    hits = []
    for p in paths:
        text = public_text(Path(p))
        if any(i in text for i in ids) or any(v in text for v in secrets_):
            hits.append(Path(p).name)
    return hits


def control_totals(T: dict, R: Report) -> None:
    sec = "20 Published data"
    for name in sorted(T):
        R.add(f"CT-ROWS-{name}", CONTROL, sec, "Row count", len(T[name]), None, "recorded", name)
    def money(x):
        return f"{Decimal(int(x.sum())) / 100:.2f}"
    tr, cd, iw = T["fact_traffic_day"], T["fact_sales_category_day"], T["fact_sales_item_week"]
    R.add("CT-01", CONTROL, sec, "Total transactions", int(ints(tr.transactions).sum()), None, "recorded", "fact_traffic_day")
    R.add("CT-02", CONTROL, sec, "Total items", int(ints(tr["items"]).sum()), None, "recorded", "fact_traffic_day")
    R.add("CT-03", CONTROL, sec, "Total net sales", money(units(cd.net_sales)), None, "recorded", "fact_sales_category_day")
    R.add("CT-04", CONTROL, sec, "Total net units", int(ints(cd.net_units).sum()), None, "recorded", "fact_sales_category_day")
    R.add("CT-05", CONTROL, sec, "Total net sales", money(units(iw.net_sales)), None, "recorded", "fact_sales_item_week")
    R.add("CT-06", CONTROL, sec, "Total net units", int(ints(iw.net_units).sum()), None, "recorded", "fact_sales_item_week")
    inv = T["fact_inventory_month"]
    R.add("CT-07", CONTROL, sec, "Total cost of goods, actuals",
          f"{Decimal(int(units(inv.cost_of_goods[inv.scenario_id == 'ACT']).sum())) / 10000:.4f}", None, "recorded",
          "fact_inventory_month", "ACT")
    cdm = T["fact_cash_debt_month"]
    act = cdm[cdm.scenario_id == "ACT"]
    last = act.iloc[int(np.argmax(ints(act.fiscal_year) * 100 + ints(act.fiscal_month)))]
    R.add("CT-08", CONTROL, sec, "Closing cash at the last actual month", last.cash, None, "recorded",
          "fact_cash_debt_month", "ACT")


def check_manifest(staging: Path, names: list, R: Report) -> None:
    sec = "20 Published data"
    m = pd.read_csv(staging / "manifest.csv", dtype=str, keep_default_na=False)
    problems = []
    listed = set(m.file)
    expected = {f"{n}.csv" for n in names}
    if listed != expected:
        problems.append(f"manifest lists {sorted(listed ^ expected)[:3]} differently from the staged tables")
    for r in m.itertuples(index=False):
        p = staging / r.file
        if not p.exists():
            problems.append(f"{r.file} missing")
            continue
        if sha256_file(p) != r.sha256:
            problems.append(f"{r.file}: stale hash")
        if sum(1 for _ in open(p, "rb")) - 1 != int(r.rows):
            problems.append(f"{r.file}: row count differs")
    R.hard("HC-34", sec, "The canonical manifest lists every table with its current SHA-256 hash and row count"
           + ("" if not problems else f" ({problems[0]})"), not problems, "manifest")


def metadata_checks(meta: dict, engine_root: Path, R: Report) -> None:
    from . import __version__
    from .publish import engine_source_sha256
    sec = "23 Data outputs"
    ok_commit = bool(re.fullmatch(r"[0-9a-f]{40}", meta.get("git_commit", "")))
    R.add("MD-01", META, sec, "GitHub commit of the engine code (40 hex characters)", meta.get("git_commit", ""),
          None, "pass" if ok_commit else "fail")
    R.add("MD-02", META, sec, "Engine version (package and pyproject agree)", __version__, None,
          "pass" if meta.get("engine_version") == __version__ else "fail")
    start = meta.get("engine_source_sha256", "")
    R.add("MD-03", META, sec, "SHA-256 of the engine source files the build started from; unchanged at the end",
          start, None, "pass" if start and engine_source_sha256(engine_root) == start else "fail")
    git = meta.get("git_check", "")
    R.add("MD-04", META, sec, "Commit against the local Git checkout", git, None,
          "fail" if git.startswith("mismatch") or git.startswith("uncommitted") else "pass")
    R.add("MD-05", META, sec, "Dataset hash (SHA-256 of the canonical manifest)", meta.get("dataset_sha256", ""), None,
          "pass" if re.fullmatch(r"[0-9a-f]{64}", meta.get("dataset_sha256", "")) else "fail")


# ------------------------------------------------------------------ verifying a published release

def verify_published(engine_root: Path) -> list:
    """Check data/ against itself and against the current engine source. Anyone can run this: it needs only the
    published files and the repository. Returns a list of problems (empty when the release is consistent)."""
    from . import __version__
    from .config import load_config
    from .outputs import load_dictionary
    from .publish import engine_source_sha256, round_trip_sha256
    import tempfile
    data = engine_root / "data"
    if not (data / "manifest.csv").exists():
        return ["data/manifest.csv not found: nothing has been released"]
    m = pd.read_csv(data / "manifest.csv", dtype=str, keep_default_na=False)
    problems = []
    for col in ("dataset_sha256", "engine_version", "git_commit", "engine_source_sha256", "pyarrow_version"):
        if m[col].nunique() != 1 or not m[col].iloc[0]:
            problems.append(f"manifest: {col} missing or inconsistent")
    meta = m.iloc[0]
    if not re.fullmatch(r"[0-9a-f]{40}", meta.git_commit):
        problems.append("manifest: git_commit is not a 40-character commit SHA")
    if meta.engine_version != __version__:
        problems.append(f"stale: data built by engine {meta.engine_version}, the code is {__version__}")
    if meta.engine_source_sha256 != engine_source_sha256(engine_root):
        problems.append("stale: the engine source has changed since this data was built")
    dictionary = load_dictionary(load_config().structure_dir)
    with tempfile.TemporaryDirectory() as tmp:
        for r in m.itertuples(index=False):
            if r.parquet_file:
                p = data / r.parquet_file
                if not p.exists():
                    problems.append(f"{r.parquet_file} missing")
                    continue
                if sha256_file(p) != r.parquet_sha256:
                    problems.append(f"{r.parquet_file}: hash differs from the manifest")
                if round_trip_sha256(p, r.table_name, dictionary, Path(tmp)) != r.csv_sha256:
                    problems.append(f"{r.parquet_file}: does not reproduce the canonical CSV")
            else:
                p = data / f"{r.table_name}.csv"
                if not p.exists() or sha256_file(p) != r.csv_sha256:
                    problems.append(f"{r.table_name}.csv missing or its hash differs from the manifest")
                elif len(pd.read_csv(p, dtype=str, keep_default_na=False)) != int(r.rows):
                    problems.append(f"{r.table_name}.csv: row count differs from the manifest")
    listed = {r.parquet_file or f"{r.table_name}.csv" for r in m.itertuples(index=False)} | {"manifest.csv", "README.md"}
    extra = sorted(p.name for p in data.iterdir() if p.is_file() and p.name not in listed)
    if extra:
        problems.append(f"files in data/ not in the manifest: {extra[:3]}")
    rc = data / f"{REPORT}.csv"
    if rc.exists():
        r = pd.read_csv(rc, dtype=str, keep_default_na=False)
        if (r.dataset_sha256 != meta.dataset_sha256).any() or (r.git_commit != meta.git_commit).any():
            problems.append("release_checks.csv belongs to a different dataset or commit")
        if ((r.check_class.isin([HARD, META])) & (r.result != "pass")).any():
            problems.append("release_checks.csv records a failed hard check")
    return problems


def main():
    import sys
    from .config import ENGINE_ROOT
    problems = verify_published(ENGINE_ROOT)
    if problems:
        print("The published data does not verify:")
        for p in problems:
            print(f"  {p}")
        sys.exit(1)
    print("The published data verifies: every file matches the manifest, every Parquet file reproduces its canonical "
          "CSV, and the data was built from the current engine source.")


if __name__ == "__main__":
    main()
