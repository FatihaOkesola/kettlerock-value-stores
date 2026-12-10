"""Canonical CSV output, driven by the data dictionary, and the manifest.

The CSV files written here are the single source of truth. Every column is serialized from its entry in
config/structure/data_dictionary.csv, never from pandas defaults:

- text: written as given; an empty value means null
- integer: whole numbers only, no decimal point
- decimal: exactly `scale` decimal places, formatted by integer arithmetic (no float printing); a value that would
  need rounding to reach its scale is an error, not a silent change
- date: YYYY-MM-DD

Columns must appear in the dictionary's order, and a column that is not nullable may never be empty. Rows keep the
order the engine gives them (every table is sorted by its key before it reaches the writer). Files are UTF-8 with
`\n` line endings, so the same inputs always produce the same bytes. Each file's SHA-256 hash and row count go
into manifest.csv.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np
import pandas as pd

DICTIONARY_COLUMNS = ["table_name", "ordinal", "column_name", "data_type", "scale", "nullable", "unit", "grain",
                      "definition", "origin_tag", "source_id"]
DATA_TYPES = {"text", "integer", "decimal", "date"}
ORIGIN_TAGS = set("RBOASED")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class SerializationError(ValueError):
    """A value does not fit its dictionary entry; the table is not written."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_dictionary(structure_dir: Path) -> pd.DataFrame:
    d = pd.read_csv(structure_dir / "data_dictionary.csv", dtype=str, keep_default_na=False)
    if list(d.columns) != DICTIONARY_COLUMNS:
        raise SerializationError(f"data_dictionary.csv columns must be {DICTIONARY_COLUMNS}")
    return d


def table_spec(dictionary: pd.DataFrame, name: str) -> pd.DataFrame:
    spec = dictionary[dictionary.table_name == name].copy()
    if spec.empty:
        raise SerializationError(f"{name}: no entry in the data dictionary")
    spec["ordinal"] = spec.ordinal.astype(int)
    return spec.sort_values("ordinal").reset_index(drop=True)


def _is_null(s: pd.Series) -> pd.Series:
    return s.isna() | (s.astype(str).isin(["", "nan", "None", "NaT", "<NA>"]))


def _format_scaled(units: np.ndarray, scale: int) -> np.ndarray:
    """Whole numbers of 10**-scale units -> fixed-point strings, by integer arithmetic only."""
    neg = units < 0
    a = np.abs(units)
    if scale == 0:
        body = a.astype(str)
    else:
        q, r = np.divmod(a, 10 ** scale)
        body = np.char.add(np.char.add(q.astype(str), "."), np.char.zfill(r.astype(str), scale))
    return np.where(neg, np.char.add("-", body), body)


def serialize_column(values: pd.Series, data_type: str, scale: int | None, nullable: bool, label: str) -> pd.Series:
    null = _is_null(values).to_numpy()
    if null.any() and not nullable:
        raise SerializationError(f"{label}: {int(null.sum())} empty values in a column that is not nullable")
    out = np.full(len(values), "", dtype=object)
    keep = ~null
    if not keep.any():
        return pd.Series(out, index=values.index)
    v = values[keep]
    if data_type == "text":
        out[keep] = v.astype(str).to_numpy()
    elif data_type == "date":
        s = v.astype(str).str.slice(0, 10)
        bad = ~s.str.match(_DATE)
        if bad.any():
            raise SerializationError(f"{label}: not a YYYY-MM-DD date: {s[bad].iloc[0]!r}")
        out[keep] = s.to_numpy()
    elif data_type in ("integer", "decimal"):
        sc = 0 if data_type == "integer" else int(scale)
        x = pd.to_numeric(v.astype(str) if v.dtype == object else v, errors="coerce").to_numpy(dtype=float)
        if np.isnan(x).any():
            raise SerializationError(f"{label}: non-numeric value {v[np.isnan(x)].iloc[0]!r}")
        scaled = x * 10.0 ** sc
        units = np.round(scaled)
        gap = np.abs(scaled - units)
        if (gap > 1e-3).any():
            i = int(np.argmax(gap))
            raise SerializationError(f"{label}: {x[i]!r} has more than {sc} decimal places")
        if np.abs(units).max() >= 2 ** 53:
            raise SerializationError(f"{label}: value too large to serialize exactly")
        out[keep] = _format_scaled(units.astype(np.int64), sc)
    else:
        raise SerializationError(f"{label}: unknown data type {data_type!r}")
    return pd.Series(out, index=values.index)


def serialize_table(df: pd.DataFrame, name: str, dictionary: pd.DataFrame) -> pd.DataFrame:
    spec = table_spec(dictionary, name)
    if list(df.columns) != list(spec.column_name):
        missing = set(spec.column_name) - set(df.columns)
        extra = set(df.columns) - set(spec.column_name)
        raise SerializationError(f"{name}: columns differ from the dictionary (missing {sorted(missing)}, "
                                 f"not in the dictionary {sorted(extra)}, or out of order)")
    cols = {}
    for r in spec.itertuples(index=False):
        scale = int(r.scale) if r.scale != "" else None
        cols[r.column_name] = serialize_column(df[r.column_name], r.data_type, scale, r.nullable == "1",
                                               f"{name}.{r.column_name}")
    return pd.DataFrame(cols, columns=list(spec.column_name))


def write_table(df: pd.DataFrame, name: str, out_dir: Path, dictionary: pd.DataFrame) -> dict:
    out = serialize_table(df.reset_index(drop=True), name, dictionary)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.csv"
    out.to_csv(path, index=False, lineterminator="\n", encoding="utf-8")
    return {"file": path.name, "sha256": sha256_file(path), "rows": len(out)}


def write_manifest(entries: list[dict], out_dir: Path) -> Path:
    manifest = pd.DataFrame(entries, columns=["file", "sha256", "rows"]).sort_values("file").reset_index(drop=True)
    path = out_dir / "manifest.csv"
    manifest.to_csv(path, index=False, lineterminator="\n")
    return path
