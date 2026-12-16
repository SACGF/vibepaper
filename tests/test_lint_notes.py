"""Lint notes for checks that could not run or lists gone stale (#45, #57)."""

import subprocess
import sys

from vibepaper.cli import _stale_unused_ok

CTX = {"lod": {"a": 1, "b_raw": 2}, "bench": {"raw_x": 3}}


def test_unused_ok_stale_only_when_namespace_loaded():
    stale, unloaded = _stale_unused_ok(
        ["lod.*", "lod.gone_*", "bench.raw_*", "panel.*", "panel_specs.x", "*_raw", "*.nothing"],
        CTX)
    assert stale == ["lod.gone_*", "*.nothing"]
    assert unloaded == ["panel.*", "panel_specs.x"]


def test_unused_ok_namespace_glob():
    # The namespace part is itself a glob: 'l*.zzz' can be checked against lod.
    stale, unloaded = _stale_unused_ok(["l*.zzz", "q*.zzz"], CTX)
    assert stale == ["l*.zzz"] and unloaded == ["q*.zzz"]


def test_lint_unused_notes_missing_namespace(tmp_path):
    (tmp_path / "paper").mkdir()
    (tmp_path / "paper" / "results.md").write_text("We saw {{ lod.a }} things.\n")
    facts = tmp_path / "output" / "facts"
    facts.mkdir(parents=True)
    (facts / "lod.csv").write_text("field,value\na,1\nb_raw,2\n")
    (tmp_path / "paper.toml").write_text(
        '[paper]\nsections = ["paper/results.md"]\n'
        '[lint]\nunused_ok = ["lod.b_*", "lod.gone", "panel_empirical.*"]\n')
    out = subprocess.run([sys.executable, "-m", "vibepaper", "lint", "--unused"],
                         cwd=tmp_path, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "match no fact (remove them): 'lod.gone'\n" in out.stdout
    assert "namespace is loaded: 'panel_empirical.*'" in out.stdout
    assert "Every fact is referenced." in out.stdout
