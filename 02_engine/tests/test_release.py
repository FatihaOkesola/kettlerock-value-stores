"""Milestone 8: the data dictionary, the canonical writer, the published Parquet copies and the release gate.

The gate's checks are run on the public test world, then on deliberately broken copies of it: a check that cannot
fail is not a check."""
import re

import pandas as pd
import pytest

from kettlerock_engine import checks as C
from kettlerock_engine.config import ENGINE_ROOT
from kettlerock_engine.outputs import SerializationError, serialize_column, serialize_table
from kettlerock_engine.publish import (csv_to_parquet, engine_source_sha256, promote_all, round_trip_sha256)


# ---------------------------------------------------------------- dictionary

def _ddl():
    sql = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ENGINE_ROOT / "schemas").glob("0*.sql")))
    out = {}
    for name, body in re.findall(r"CREATE TABLE (\w+) \((.*?)\n\);", sql, re.S):
        pk = re.search(r"PRIMARY KEY \(([^)]*)\)", body)
        pk = [c.strip() for c in pk.group(1).split(",")] if pk else []
        cols = []
        for ln in body.strip().splitlines():
            t = ln.strip().rstrip(",")
            if not t or t.upper().startswith(("PRIMARY", "FOREIGN", "UNIQUE", "CONSTRAINT")):
                continue
            c, typ = t.split()[:2]
            m = re.match(r"NUMERIC\((\d+),\s*(\d+)\)", typ)
            dt, sc = (("decimal", m.group(2)) if m else ("integer", "0") if typ in ("INTEGER", "SMALLINT")
                      else ("date", "") if typ == "DATE" else ("text", ""))
            cols.append((c, dt, sc, "NOT NULL" in t.upper() or c in pk))
        out[name] = cols
    return out


def test_dictionary_matches_the_sql_definitions(dictionary):
    ddl = _ddl()
    assert set(ddl) == set(dictionary.table_name)
    for name, cols in ddl.items():
        spec = dictionary[dictionary.table_name == name].assign(o=lambda d: d.ordinal.astype(int)).sort_values("o")
        assert list(spec.column_name) == [c for c, *_ in cols], name
        for (c, dt, sc, notnull), r in zip(cols, spec.itertuples()):
            assert (r.data_type, r.scale) == (dt, sc), f"{name}.{c}"
            assert (r.nullable == "0") == notnull, f"{name}.{c}"


def test_dictionary_is_complete_and_valid(staged, dictionary, cfg):
    d, names, T = staged
    sources = set(pd.read_csv(cfg.calibrated_parameters.parent / "benchmark_sources.csv", dtype=str).source_id)
    R = C.Report()
    C.check_dictionary(T, dictionary, names + [C.REPORT], R, sources)
    assert not R.failures, R.failures
    assert set(names) | {C.REPORT} == set(dictionary.table_name)


def test_dictionary_check_rejects_a_missing_entry(staged, dictionary, cfg):
    d, names, T = staged
    R = C.Report()
    C.check_dictionary(T, dictionary[~((dictionary.table_name == "fact_pnl_month") & (dictionary.column_name == "amount"))],
                       names + [C.REPORT], R, set())
    assert R.failures


# ---------------------------------------------------------------- canonical writer

def test_writer_uses_the_declared_scale():
    out = serialize_column(pd.Series([0.4, 78.75, 0, -1.5, "2.10"]), "decimal", 2, False, "t.c")
    assert list(out) == ["0.40", "78.75", "0.00", "-1.50", "2.10"]
    assert list(serialize_column(pd.Series([3, "4", 5.0]), "integer", 0, False, "t.c")) == ["3", "4", "5"]
    assert list(serialize_column(pd.Series(["2024-02-04", None]), "date", None, True, "t.c")) == ["2024-02-04", ""]


@pytest.mark.parametrize("values,data_type,scale,nullable", [
    ([1.234], "decimal", 2, False),          # would need rounding
    ([None], "decimal", 2, False),           # empty in a column that is not nullable
    ([1.5], "integer", 0, False),            # not a whole number
    (["04/02/2024"], "date", None, False),   # not YYYY-MM-DD
    (["abc"], "decimal", 4, False),          # not a number
])
def test_writer_refuses_values_that_do_not_fit(values, data_type, scale, nullable):
    with pytest.raises(SerializationError):
        serialize_column(pd.Series(values, dtype=object), data_type, scale, nullable, "t.c")


def test_writer_refuses_columns_out_of_dictionary_order(history, dictionary):
    df = history["fact_pnl_month"]
    with pytest.raises(SerializationError):
        serialize_table(df[list(reversed(df.columns))], "fact_pnl_month", dictionary)
    with pytest.raises(SerializationError):
        serialize_table(df.assign(extra=1), "fact_pnl_month", dictionary)


def test_every_staged_decimal_has_its_scale(staged, dictionary):
    d, names, T = staged
    for r in dictionary[(dictionary.data_type == "decimal") & dictionary.table_name.isin(names)].itertuples():
        s = T[r.table_name][r.column_name]
        s = s[s != ""]
        assert s.str.fullmatch(rf"-?\d+\.\d{{{r.scale}}}").all(), f"{r.table_name}.{r.column_name}"


# ---------------------------------------------------------------- Parquet copies

@pytest.mark.parametrize("name", ["fact_cash_debt_month", "fact_price_change", "ref_data_dictionary", "dim_store",
                                  "fact_sales_item_week"])
def test_parquet_round_trip_is_byte_identical_and_deterministic(staged, dictionary, tmp_path, name):
    d, names, T = staged
    a, b = tmp_path / "a.parquet", tmp_path / "b.parquet"
    csv_to_parquet(d / f"{name}.csv", a, name, dictionary)
    csv_to_parquet(d / f"{name}.csv", b, name, dictionary)
    assert a.read_bytes() == b.read_bytes()
    from kettlerock_engine.outputs import sha256_file
    assert round_trip_sha256(a, name, dictionary, tmp_path / "rt") == sha256_file(d / f"{name}.csv")


def test_parquet_amounts_are_fixed_point_decimals(staged, dictionary, tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    d, names, T = staged
    csv_to_parquet(d / "fact_pnl_month.csv", tmp_path / "p.parquet", "fact_pnl_month", dictionary)
    t = pq.read_table(tmp_path / "p.parquet")
    assert t.schema.field("amount").type == pa.decimal128(38, 4)
    assert t.schema.field("fiscal_year").type == pa.int64()


# ---------------------------------------------------------------- the gate on the test world

def test_hard_checks_pass_on_the_test_world(staged, params):
    from kettlerock_engine.finance import to_v
    d, names, T = staged
    R = C.Report()
    C.check_sales(T, R)
    C.check_pnl_and_inventory(T, R)
    C.check_cash_and_debt(T, R, to_v(params.value("CAP-03")))
    C.check_manifest(d, names, R)
    assert not R.failures, R.failures
    assert len(R.rows) > 40


def _break(T, table, column, row=0, delta="0.01"):
    from decimal import Decimal
    x = {k: v for k, v in T.items()}
    df = x[table].copy()
    v = df.at[row, column]
    df.at[row, column] = str(Decimal(v) + Decimal(delta)) if "." in v else str(int(v) + int(Decimal(delta) * 100 or 1))
    x[table] = df
    return x


@pytest.mark.parametrize("table,column,delta,expect", [
    ("fact_sales_item_week", "gross_sales", "0.01", {"HC-04-fact_sales_item_week", "HC-05", "HC-06"}),
    ("fact_traffic_day", "items", "0.01", {"HC-02"}),
    ("fact_sales_category_day", "net_units", "0.01", {"HC-03-fact_sales_category_day"}),
    ("fact_inventory_month", "closing_inventory", "0.0001", {"HC-16"}),
    ("fact_cash_debt_month", "cash", "0.0001", {"HC-19-ACT", "HC-20-ACT"}),
    ("fact_pnl_month", "amount", "0.0001", {"HC-23-ACT"}),
])
def test_the_gate_catches_a_one_unit_error(staged, params, table, column, delta, expect):
    from kettlerock_engine.finance import to_v
    d, names, T = staged
    row = 1 if table == "fact_cash_debt_month" else 0
    B = _break(T, table, column, row, delta)
    R = C.Report()
    C.check_sales(B, R)
    C.check_pnl_and_inventory(B, R)
    C.check_cash_and_debt(B, R, to_v(params.value("CAP-03")))
    failed = {r["check_id"] for r in R.failures}
    assert expect <= failed, failed


def test_price_check_must_change_once_prices_change(staged):
    d, names, T = staged
    B = dict(T)
    B["fact_price_change"] = pd.DataFrame([{"product_id": "P001", "effective_date": "2027-03-01", "old_price_point": "1.25",
                                            "new_price_point": "1.50", "scope": "all stores", "store_ids": ""}])
    R = C.Report()
    C.check_sales(B, R)
    assert "HC-05" in {r["check_id"] for r in R.failures}


def test_the_manifest_check_catches_a_stale_hash(staged, tmp_path):
    import shutil
    d, names, T = staged
    copy = tmp_path / "copy"
    shutil.copytree(d, copy)
    with open(copy / "dim_store.csv", "a", encoding="utf-8") as f:
        f.write("\n")
    R = C.Report()
    C.check_manifest(copy, names, R)
    assert R.failures


def test_capex_projects_one_row_per_version_and_project(history):
    dp, cx = history["dim_capex_project"], history["fact_capex_month"]
    assert not dp.duplicated(["scenario_id", "project_id"]).any()
    assert len(dp) == len(cx.drop_duplicates(["scenario_id", "project_id"]))
    assert dp.groupby("project_id").scenario_id.nunique().max() > 1      # IDs repeat across versions


def test_no_price_point_changed_in_the_core_history(tables):
    assert tables["fact_price_change"].empty
    assert list(tables["fact_price_change"].columns) == ["product_id", "effective_date", "old_price_point",
                                                          "new_price_point", "scope", "store_ids"]


def test_leak_scan_finds_a_planted_value(tmp_path):
    sealed = "sealed_parameter_id,value\nSW-99,0.1234567891\n"
    clean, dirty = tmp_path / "a.csv", tmp_path / "b.csv"
    clean.write_text("x\n0.1235\n")
    dirty.write_text("x\n0.1234567891\n")
    assert C.scan_for_leaks([clean], sealed) == []
    assert C.scan_for_leaks([dirty], sealed) == ["b.csv"]


# ---------------------------------------------------------------- metadata and promotion

def test_source_hash_ignores_line_endings(tmp_path):
    for sub, eol in (("a", "\n"), ("b", "\r\n")):
        root = tmp_path / sub
        (root / "src" / "kettlerock_engine").mkdir(parents=True)
        (root / "src" / "kettlerock_engine" / "x.py").write_bytes(f"a = 1{eol}b = 2{eol}".encode())
    assert engine_source_sha256(tmp_path / "a") == engine_source_sha256(tmp_path / "b")


def test_release_refuses_to_run_without_a_commit(cfg):
    from kettlerock_engine.build import release
    assert release(cfg, "") == 2
    assert release(cfg, "not-a-sha") == 2


def _two_releases(tmp_path):
    pairs = []
    for name in ("csv", "data"):
        target, staging = tmp_path / name, tmp_path / f"{name}_staging"
        target.mkdir()
        (target / "old.txt").write_text("old")
        staging.mkdir()
        (staging / "new.txt").write_text("new")
        pairs.append((staging, target))
    return pairs


def test_promote_all_replaces_both_folders(tmp_path):
    pairs = _two_releases(tmp_path)
    promote_all(pairs)
    for staging, target in pairs:
        assert [p.name for p in target.iterdir()] == ["new.txt"]
        assert not staging.exists() and not target.with_name(target.name + "_previous").exists()


def test_promote_all_rolls_back_when_the_second_folder_is_locked(tmp_path, monkeypatch):
    from pathlib import Path
    pairs = _two_releases(tmp_path)
    real_rename = Path.rename

    def locked(self, target):
        if self.name == "data_staging":            # the second promotion hits a OneDrive lock
            raise PermissionError("locked")
        return real_rename(self, target)
    monkeypatch.setattr(Path, "rename", locked)
    with pytest.raises(RuntimeError):
        promote_all(pairs, attempts=2, wait_seconds=0)
    for staging, target in pairs:                  # neither folder holds a mixed release
        assert [p.name for p in target.iterdir()] == ["old.txt"]
        assert [p.name for p in staging.iterdir()] == ["new.txt"]


def test_leak_scan_reads_parquet_values(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    sealed = "sealed_parameter_id,value\nSWP-99,0.1234567891\n"
    p = tmp_path / "t.parquet"
    from decimal import Decimal
    col = pa.array([Decimal("0.1234567891")], type=pa.decimal128(38, 10))
    pq.write_table(pa.table({"x": col}), p, compression="zstd")
    assert b"0.1234567891" not in p.read_bytes()    # stored as a binary integer: a byte search would miss it
    assert C.scan_for_leaks([p], sealed) == ["t.parquet"]


def test_release_gate_and_leak_test_scan_the_same_files(cfg):
    paths = {p.parent for p in C.public_paths(cfg, ENGINE_ROOT)}
    for folder in (ENGINE_ROOT / "notebooks", cfg.structure_dir, ENGINE_ROOT / "validation"):
        assert folder in paths


def test_report_frame_carries_metadata_on_every_row():
    R = C.Report()
    R.hard("HC-02", "s", "d", 0)
    R.add("CT-01", C.CONTROL, "s", "d", 5, None, "recorded")
    f = R.frame({"dataset_sha256": "a" * 64, "engine_version": "1.0.0", "git_commit": "b" * 40,
                 "engine_source_sha256": "c" * 64})
    assert (f.git_commit == "b" * 40).all() and list(f.check_id) == ["HC-02", "CT-01"]
    assert not R.failures
    R.hard("HC-03", "s", "d", 1)
    assert [r["check_id"] for r in R.failures] == ["HC-03"]
