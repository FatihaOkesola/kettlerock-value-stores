"""Milestone 8: the published copies of the dataset and the safe replacement of the output folders.

The canonical CSVs (output/csv, private until the seed is released) are the single source of truth. The
published copies in 02_engine/data are Parquet files derived from them:

- every column is typed from the data dictionary: text as string, integer as int64, decimal as a fixed-point
  decimal at the dictionary's scale (never floating point), date as a calendar date;
- Parquet bytes depend on the pyarrow version, which is pinned in pyproject.toml and recorded in the manifest;
- the round trip reads each Parquet file back, serializes it with the same canonical writer, and must reproduce
  the canonical CSV byte for byte.

data/manifest.csv lists, for every published table, its row count, the canonical CSV's SHA-256 hash and the
Parquet file's SHA-256 hash, with the dataset hash, engine version, GitHub commit, engine source hash and pyarrow
version on every row.
"""
from __future__ import annotations

import hashlib
import shutil
import time
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .outputs import table_spec, write_table

PUBLIC_MANIFEST_COLUMNS = ["table_name", "rows", "csv_sha256", "parquet_file", "parquet_sha256", "dataset_sha256",
                           "engine_version", "git_commit", "engine_source_sha256", "pyarrow_version"]
SOURCE_GLOBS = ["src/kettlerock_engine/*.py", "schemas/*.sql", "config/*.toml", "config/structure/*.csv"]


def engine_source_sha256(engine_root: Path) -> str:
    """One hash over the engine's source: code, SQL, configuration and structure files, in path order, with line
    endings normalized so a Windows checkout and a Linux checkout give the same hash."""
    h = hashlib.sha256()
    files = sorted({p for g in SOURCE_GLOBS for p in engine_root.glob(g) if p.is_file()})
    for p in files:
        h.update(p.relative_to(engine_root).as_posix().encode() + b"\0")
        h.update(p.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()


def _arrow_type(data_type: str, scale: str):
    if data_type == "text":
        return pa.string()
    if data_type == "integer":
        return pa.int64()
    if data_type == "decimal":
        return pa.decimal128(38, int(scale))
    if data_type == "date":
        return pa.date32()
    raise ValueError(data_type)


def csv_to_parquet(csv_path: Path, parquet_path: Path, name: str, dictionary: pd.DataFrame) -> None:
    spec = table_spec(dictionary, name)
    raw = pd.read_csv(csv_path, dtype=str, keep_default_na=False)
    arrays, fields = [], []
    for r in spec.itertuples(index=False):
        values = raw[r.column_name].tolist()
        s = pa.array([None if v == "" else v for v in values], type=pa.string())
        t = _arrow_type(r.data_type, r.scale)
        arrays.append(s if t == pa.string() else s.cast(t))
        fields.append(pa.field(r.column_name, t, nullable=r.nullable == "1"))
    table = pa.Table.from_arrays(arrays, schema=pa.schema(fields))
    parquet_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, parquet_path, compression="zstd", compression_level=9, use_dictionary=True,
                   write_statistics=True, version="2.6", data_page_version="1.0")


def parquet_to_frame(parquet_path: Path) -> pd.DataFrame:
    """Read a published Parquet file back as text, ready for the canonical writer."""
    t = pq.read_table(parquet_path)
    cols = {}
    for name in t.column_names:
        col = t.column(name)
        text = col if col.type == pa.string() else col.cast(pa.string())
        cols[name] = pd.Series(text.to_pylist(), dtype=object).fillna("")
    return pd.DataFrame(cols, columns=t.column_names)


def round_trip_sha256(parquet_path: Path, name: str, dictionary: pd.DataFrame, work_dir: Path) -> str:
    entry = write_table(parquet_to_frame(parquet_path), name, work_dir, dictionary)
    return entry["sha256"]


def write_public_manifest(entries: list[dict], path: Path) -> None:
    pd.DataFrame(entries, columns=PUBLIC_MANIFEST_COLUMNS).sort_values("table_name").to_csv(
        path, index=False, lineterminator="\n")


def promote_all(pairs: list, attempts: int = 10, wait_seconds: float = 2.0) -> None:
    """Replace every target folder with its staging folder as one transaction: either all are replaced or none are.

    Each target is first renamed to <name>_previous, then each staging folder takes its target's name. If any step
    fails (on Windows a synced or open file can lock a folder for a moment), every step already taken is undone in
    reverse, so the previous release stays whole, and the whole transaction is retried. Only when every target is in
    place are the previous folders deleted."""
    last = None
    for _ in range(attempts):
        moved, placed = [], []
        try:
            for staging, target in pairs:
                old = target.with_name(target.name + "_previous")
                if old.exists():
                    shutil.rmtree(old)
            for staging, target in pairs:
                if target.exists():
                    old = target.with_name(target.name + "_previous")
                    target.rename(old)
                    moved.append((target, old))
            for staging, target in pairs:
                staging.rename(target)
                placed.append((staging, target))
        except PermissionError as e:
            last = e
            try:
                for staging, target in reversed(placed):
                    target.rename(staging)
                for target, old in reversed(moved):
                    old.rename(target)
            except OSError as undo:
                raise RuntimeError(
                    "A folder was locked part-way through replacing the release and could not be put back "
                    f"automatically ({undo}). The previous release is in the *_previous folders and the new one in "
                    "the *_staging folders: close any open files, pause OneDrive, and rename them back by hand, or "
                    "run the build again.") from e
            time.sleep(wait_seconds)
            continue
        for _, old in moved:
            shutil.rmtree(old, ignore_errors=True)
        return
    raise RuntimeError("Could not replace the release folders (a file in them may be open or being synced: close it, "
                       f"pause OneDrive if needed, and run the build again). The previous release is unchanged. ({last})")
