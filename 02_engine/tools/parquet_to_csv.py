"""Rebuild the canonical CSVs from the published Parquet files.

The canonical CSVs stay private until the seed is released; the published Parquet files reproduce them byte for
byte. This writes them to output/csv, with their manifest, the release report and its report_manifest.csv, so the
PostgreSQL loaders in schemas/ run unchanged. Each file's hash, and the report's row count, is checked against
data/manifest.csv.

Run from the 02_engine folder:  python tools/parquet_to_csv.py
"""
import shutil
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kettlerock_engine.config import ENGINE_ROOT, load_config          # noqa: E402
from kettlerock_engine.outputs import load_dictionary, sha256_file, write_manifest, write_table   # noqa: E402
from kettlerock_engine.publish import parquet_to_frame                 # noqa: E402

if __name__ == "__main__":
    cfg = load_config()
    data = ENGINE_ROOT / "data"
    m = pd.read_csv(data / "manifest.csv", dtype=str, keep_default_na=False)
    dictionary = load_dictionary(cfg.structure_dir)
    out = cfg.output_dir
    out.mkdir(parents=True, exist_ok=True)
    entries, bad = [], []
    for r in m.itertuples(index=False):
        if not r.parquet_file:
            # the release report: published as CSV, outside the canonical dataset; checked against its own row
            # count and hash, and recorded in report_manifest.csv for the PostgreSQL loader
            dest = out / f"{r.table_name}.csv"
            shutil.copyfile(data / f"{r.table_name}.csv", dest)
            n = len(pd.read_csv(dest, dtype=str, keep_default_na=False))
            ok = sha256_file(dest) == r.csv_sha256 and n == int(r.rows)
            if not ok:
                bad.append(r.table_name)
            pd.DataFrame([{"file": dest.name, "sha256": sha256_file(dest), "rows": n}]).to_csv(
                out / "report_manifest.csv", index=False, lineterminator="\n")
            print(f"{dest.name:<30}{n:>9} rows  {'matches' if ok else 'DIFFERS'}")
            continue
        e = write_table(parquet_to_frame(data / r.parquet_file), r.table_name, out, dictionary)
        entries.append(e)
        if e["sha256"] != r.csv_sha256:
            bad.append(r.table_name)
        print(f"{e['file']:<30}{e['rows']:>9} rows  {'matches' if e['sha256'] == r.csv_sha256 else 'DIFFERS'}")
    write_manifest(entries, out)
    if bad:
        sys.exit(f"These files do not reproduce the canonical CSVs: {bad}")
    print(f"Wrote {len(entries)} canonical CSVs and the release report to {out}; every hash and row count "
          "matches data/manifest.csv.")
