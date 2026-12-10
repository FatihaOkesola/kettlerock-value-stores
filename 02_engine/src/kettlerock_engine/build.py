"""Command-line entry point: python -m kettlerock_engine.build

Builds the structure tables (Milestone 1) and, once the world is sealed and the seal
verifies, the trading history (Milestone 3 onward): traffic, sales, cost of goods and
inventory, then costs, capital and cash, then the plan versions. Every table is written as a canonical CSV with its hash and row count in
manifest.csv.
"""
from .config import load_config
from .params import Params
from .outputs import write_table, write_manifest, load_dictionary
from . import calendar, structure


def build_structure(cfg=None):
    cfg = cfg or load_config()
    params = Params(cfg.calibrated_parameters, cfg.calibrated_vectors)
    dim_store = structure.build_dim_store(cfg.structure_dir, params)
    dim_product = structure.build_dim_product(cfg.structure_dir)
    return {
        "dim_date": calendar.build_dim_date(cfg.first_fiscal_year, cfg.last_fiscal_year),
        "dim_holiday": calendar.build_dim_holiday(cfg.structure_dir, cfg.first_fiscal_year, cfg.last_fiscal_year),
        "dim_store": dim_store,
        "dim_market": structure.build_dim_market(dim_store),
        "dim_product": dim_product,
        "fact_cost_history": structure.build_fact_cost_history(dim_product),
        "dim_account": structure.build_dim_account(),
        "dim_scenario": structure.build_dim_scenario(cfg.structure_dir),
        "dim_debt_facility": structure.build_dim_debt_facility(params),
        "fact_price_change": structure.build_fact_price_change(),
        "ref_data_dictionary": load_dictionary(cfg.structure_dir),
    }


def build_history(cfg, params, tables, keep: dict | None = None) -> dict:
    """Trading history. Refuses to run unless the seal verifies (Milestone 2)."""
    from .seal import verify_seal, SEED_FILE, SEALED_FILE
    from .traffic import build_traffic
    from .sales import generate_sales, publish
    m = verify_seal(cfg)
    seed_hex = (cfg.sealed_dir / SEED_FILE).read_text(encoding="ascii").strip()
    sealed_bytes = (cfg.sealed_dir / SEALED_FILE).read_bytes()
    for w in m["warnings"]:
        print(f"Note: {w}.")
    return build_history_from(cfg, params, tables, seed_hex, sealed_bytes, keep)


def build_history_from(cfg, params, tables, seed_hex: str, sealed_bytes: bytes, keep: dict | None = None) -> dict:
    """Traffic (Milestone 3), sales (Milestone 4), cost of goods and inventory (Milestone 5), costs, capital and
    cash (Milestone 6), the plan versions (Milestone 7) and the capital project dimension (Milestone 8).
    If `keep` is a dict, the in-memory results the release gate needs are stored in it."""
    from .traffic import build_traffic, read_sealed
    from .sales import generate_sales, publish
    from .world import seed_from_hex
    from . import inventory, finance
    traffic = build_traffic(cfg, params, tables, seed_hex, sealed_bytes, keep_components=True)
    sales = generate_sales(cfg, params, tables, traffic, seed_hex, sealed_bytes)
    inv = inventory.generate_inventory(cfg, params, tables, traffic, sales, seed_from_hex(seed_hex),
                                       read_sealed(sealed_bytes).events)
    out = inventory.add_cost_columns(publish(traffic, sales, tables), inv["context"], inv["ledger"], traffic, sales)
    out["fact_inventory_month"] = inventory.publish_inventory(inv["context"], inv["ledger"], tables)
    out["fact_cost_history"] = inv["cost_history"]
    fin = finance.generate_finance(cfg, params, tables, traffic, sales, inv)
    out.update(finance.publish_finance(fin, tables))
    # plan versions (Milestone 7): each built only from a frozen snapshot of the published tables
    import pandas as pd
    from . import plans
    published = {**tables, **out}
    results = plans.generate_plans(cfg, params, published)
    planned = plans.publish_plans(results, published, cfg, params)
    for name in ("fact_pnl_month", "fact_cash_debt_month", "fact_capex_month"):
        out[name] = pd.concat([out[name], planned.pop(name)], ignore_index=True)
    out.update(planned)
    out["dim_capex_project"] = build_dim_capex_project(out["fact_capex_month"], params)
    if keep is not None:
        keep.update({"traffic": traffic, "sales": sales, "inventory": inv, "finance": fin, "plan_results": results,
                     "actuals": published})
    return out


def build_dim_capex_project(capex, params):
    """One row per version and capital project, from that version's rows of fact_capex_month."""
    import pandas as pd
    c = capex.copy()
    c["key"] = c.fiscal_year.astype(int) * 100 + c.fiscal_month.astype(int)
    c["spend_v"] = pd.to_numeric(c.spend).mul(10000).round().astype("int64")
    g = c.sort_values("key").groupby(["scenario_id", "project_id"], sort=True)
    d = g.agg(project_type=("project_type", "first"), store_id=("store_id", "first"), spend_v=("spend_v", "sum"),
              first=("key", "min"), last=("key", "max"), in_service_date=("in_service_date", "first")).reset_index()
    standard = {"new store": params.value("SE-14"), "remodel": params.value("SE-18")}
    return pd.DataFrame({
        "scenario_id": d.scenario_id, "project_id": d.project_id, "project_type": d.project_type, "store_id": d.store_id,
        "standard_cost": d.project_type.map(lambda t: f"{standard[t]:.4f}" if t in standard else ""),
        "total_spend": d.spend_v.map(lambda v: f"{v / 10000:.4f}"),
        "first_spend_fiscal_year": d["first"] // 100, "first_spend_fiscal_month": d["first"] % 100,
        "last_spend_fiscal_year": d["last"] // 100, "last_spend_fiscal_month": d["last"] % 100,
        "in_service_date": d.in_service_date.fillna("")})


def _git_check(engine_root, commit: str) -> str:
    """Compare the commit with the local Git checkout, if there is one."""
    import shutil
    import subprocess
    if not shutil.which("git"):
        return "no git on this machine: commit recorded as given"
    try:
        head = subprocess.run(["git", "-C", str(engine_root), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except subprocess.CalledProcessError:
        return "not a Git checkout: commit recorded as given"
    if head != commit:
        return f"mismatch: the checkout is at {head}"
    dirty = subprocess.run(["git", "-C", str(engine_root), "status", "--porcelain", "--", "src", "schemas", "config"],
                           capture_output=True, text=True).stdout.strip()
    return "uncommitted changes in src, schemas or config" if dirty else "checkout matches the commit"


def release(cfg, commit: str) -> int:
    """Milestone 8: build the dataset into staging folders, run the release gate, and replace output/csv and data/
    only if every hard check passes. Returns the process exit code."""
    import re
    import shutil
    import pyarrow
    import pandas as pd
    from . import __version__
    from . import checks as C
    from .config import ENGINE_ROOT
    from .finance import to_v
    from .outputs import SerializationError, sha256_file
    from .publish import (csv_to_parquet, engine_source_sha256, promote_all, round_trip_sha256, write_public_manifest)
    from .seal import SEALED_FILE

    if not re.fullmatch(r"[0-9a-f]{40}", commit or ""):
        print("Release builds need --commit <the 40-character SHA of the GitHub commit that holds this engine code>.")
        return 2
    meta = {"git_commit": commit, "engine_version": __version__, "engine_source_sha256": engine_source_sha256(ENGINE_ROOT),
            "git_check": _git_check(ENGINE_ROOT, commit)}
    dictionary = load_dictionary(cfg.structure_dir)
    params = Params(cfg.calibrated_parameters, cfg.calibrated_vectors)
    tables = build_structure(cfg)
    keep: dict = {}
    tables.update(build_history(cfg, params, tables, keep))

    staging = cfg.output_dir.with_name(cfg.output_dir.name + "_staging")
    data_dir = ENGINE_ROOT / "data"
    data_staging = ENGINE_ROOT / "data_staging"
    for d in (staging, data_staging):
        shutil.rmtree(d, ignore_errors=True)
    failed_report = cfg.output_dir.parent / "release_checks_failed.csv"
    R = C.Report()
    names = sorted(tables)
    try:
        entries = [write_table(tables[n], n, staging, dictionary) for n in names]
    except SerializationError as e:
        print(f"Rejected: {e}")
        shutil.rmtree(staging, ignore_errors=True)
        return 1
    write_manifest(entries, staging)
    meta["dataset_sha256"] = sha256_file(staging / "manifest.csv")
    csv_hash = {e["file"][:-4]: e["sha256"] for e in entries}
    rows = {e["file"][:-4]: e["rows"] for e in entries}

    # published Parquet copies and the byte-for-byte round trip
    work = staging.with_name("roundtrip_work")
    for n in names:
        csv_to_parquet(staging / f"{n}.csv", data_staging / f"{n}.parquet", n, dictionary)
        back = round_trip_sha256(data_staging / f"{n}.parquet", n, dictionary, work)
        R.hard(f"HC-35-{n}", "20 Published data", "The Parquet file, read back through the canonical writer, "
               "reproduces the canonical CSV byte for byte", back == csv_hash[n], n)
    shutil.rmtree(work, ignore_errors=True)

    T = C.load_staged(staging, names)
    C.check_sales(T, R)
    C.check_pnl_and_inventory(T, R)
    C.check_cash_and_debt(T, R, to_v(params.value("CAP-03")))
    C.check_detail(keep, R)
    C.check_plans(T, R, keep, cfg, params)
    sources = set(pd.read_csv(cfg.calibrated_parameters.parent / "benchmark_sources.csv", dtype=str).source_id)
    C.check_dictionary(T, dictionary, names + [C.REPORT], R, sources)
    C.check_manifest(staging, names, R)
    C.control_totals(T, R)
    C.check_bands(keep, tables, (cfg.sealed_dir / SEALED_FILE).read_bytes(), ENGINE_ROOT, R)
    sealed_text = (cfg.sealed_dir / SEALED_FILE).read_text(encoding="utf-8")
    hits = C.scan_for_leaks(C.public_paths(cfg, ENGINE_ROOT, staging, data_staging), sealed_text)
    R.hard("HC-36", "15 Seed commitment", "No public file holds a sealed parameter ID or sealed value: canonical CSVs "
           "and manifest, Parquet files (read as values), notebooks, seal commitment, structure files and data "
           "dictionary, validation records" + ("" if not hits else f" (found in {hits[0]})"), not hits)
    C.metadata_checks(meta, ENGINE_ROOT, R)
    report = R.frame(meta)

    # the report itself and the public manifest must hold no sealed values either
    report_csv = staging / f"{C.REPORT}.csv"
    if R.failures:
        report.to_csv(failed_report, index=False, lineterminator="\n")
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(data_staging, ignore_errors=True)
        print(f"Rejected: {len(R.failures)} release check(s) failed. Nothing was replaced. See {failed_report}")
        for r in R.failures[:20]:
            print(f"  {r['check_id']}: {r['description']} (value {r['value']})")
        return 1
    # the release report sits beside the canonical dataset but is not part of it: the canonical manifest, and so
    # the dataset hash the report records, cannot include the report itself. Its own hash and row count go into
    # report_manifest.csv (for the PostgreSQL loader) and the public manifest.
    report_entry = write_table(report, C.REPORT, staging, dictionary)
    pd.DataFrame([report_entry]).to_csv(staging / "report_manifest.csv", index=False, lineterminator="\n")
    shutil.copyfile(report_csv, data_staging / f"{C.REPORT}.csv")
    public = [{"table_name": n, "rows": rows[n], "csv_sha256": csv_hash[n], "parquet_file": f"{n}.parquet",
               "parquet_sha256": sha256_file(data_staging / f"{n}.parquet")} for n in names]
    public.append({"table_name": C.REPORT, "rows": report_entry["rows"], "csv_sha256": report_entry["sha256"],
                   "parquet_file": "", "parquet_sha256": ""})
    for e in public:
        e.update({k: meta[k] for k in ("dataset_sha256", "engine_version", "git_commit", "engine_source_sha256")},
                 pyarrow_version=pyarrow.__version__)
    write_public_manifest(public, data_staging / "manifest.csv")
    if (data_dir / "README.md").exists():
        shutil.copyfile(data_dir / "README.md", data_staging / "README.md")
    late = C.scan_for_leaks(C.public_paths(cfg, ENGINE_ROOT, staging, data_staging), sealed_text)
    if late:
        print(f"Rejected: {late[0]} holds a sealed value. Nothing was replaced.")
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(data_staging, ignore_errors=True)
        return 1
    promote_all([(staging, cfg.output_dir), (data_staging, data_dir)])
    failed_report.unlink(missing_ok=True)
    bands = report[report.check_class == C.BAND]
    print(f"Released dataset {meta['dataset_sha256'][:12]} (engine {__version__}, commit {commit[:12]}).")
    print(f"{int((report.check_class == C.HARD).sum())} hard checks passed; "
          f"{int((bands.result == 'outside').sum())} of {len(bands) - 1} bands outside (reported, not failures).")
    for r in bands.itertuples():
        print(f"  {r.check_id} {r.description}: {r.value} ({r.result} {r.tolerance})")
    print(f"Wrote {cfg.output_dir} and {data_dir}")
    return 0


def main():
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="Build the Kettlerock dataset and run the release gate.")
    ap.add_argument("--commit", help="40-character SHA of the GitHub commit that holds this engine code")
    ap.add_argument("--structure-only", action="store_true", help="write the structure tables only (no release)")
    a = ap.parse_args()
    cfg = load_config()
    if a.structure_only:
        dictionary = load_dictionary(cfg.structure_dir)
        entries = [write_table(df, name, cfg.output_dir, dictionary) for name, df in build_structure(cfg).items()]
        write_manifest(entries, cfg.output_dir)
        print(f"Structure tables written to {cfg.output_dir}")
        return
    sys.exit(release(cfg, a.commit))


if __name__ == "__main__":
    main()
