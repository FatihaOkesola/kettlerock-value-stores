"""Milestone 8 on the real sealed world. Runs only where the private files exist.

Full regeneration: two builds of the history from the private seed give byte-identical canonical files. And, once
a release exists, the published data in data/ verifies against its manifest and the current engine source."""
import pytest

from kettlerock_engine import checks as C
from kettlerock_engine.config import ENGINE_ROOT
from kettlerock_engine.outputs import write_table
from kettlerock_engine.seal import SEALED_FILE


def test_real_full_regeneration_is_byte_identical(cfg, params, tables, dictionary, tmp_path):
    if not (cfg.sealed_dir / SEALED_FILE).exists():
        pytest.skip("No sealed file on this machine")
    from kettlerock_engine.build import build_history
    hashes = []
    for run in ("a", "b"):
        every = {**tables, **build_history(cfg, params, tables)}
        hashes.append({n: write_table(df, n, tmp_path / run, dictionary)["sha256"] for n, df in every.items()})
    assert hashes[0] == hashes[1]


def test_published_release_verifies():
    if not (ENGINE_ROOT / "data" / "manifest.csv").exists():
        pytest.skip("No release in data/ yet")
    problems = C.verify_published(ENGINE_ROOT)
    assert not problems, problems
