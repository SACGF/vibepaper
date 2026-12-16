"""FactsWriter, read_facts and Type.maybe: the producer-side helpers that paper
repos had each re-implemented in their own facts_io.py."""

import json
import logging
import math

import numpy as np
import pandas as pd
import pytest

from vibepaper.errors import ConfigError
from vibepaper.facts import (
    Count, FactTypeError, FactsWriter, Fraction, NotAFactsFile, Percent, PValue, Ratio, Text,
    read_facts, write_facts,
)
from vibepaper.render import load_facts

RULES = {"*_pct": Percent, "n_*": Count, "*_n": Count, "*_rate": Fraction,
         "*_ratio": "ratio", "*_p": PValue, "*_version": Text}


def rows(path):
    return path.read_text().splitlines()[1:]


def test_rules_type_by_field_name_first_match_wins():
    w = FactsWriter({"n_*_pct": Percent, "n_*": Count})
    assert w.type_for("n_lab_pct") is Percent
    assert w.type_for("n_labs") is Count
    assert w.type_for("mean_depth") is None


def test_write_types_values_and_round_trips(tmp_path):
    w = FactsWriter(RULES)
    path = w.write(tmp_path / "lod.csv", {
        "lod_pct": 0.42, "n_samples": np.int64(56), "detect_rate": np.float64(0.95),
        "fold_ratio": 2.5, "fisher_p": 3e-5, "cdot_version": "0.2.37",
        "label": "F2 into F1", "depth": 1000,
    }, reps_n=5.0)
    assert b"\r\n" not in path.read_bytes()
    assert rows(path) == [
        "lod_pct,0.42,percent", "n_samples,56,count", "detect_rate,0.95,fraction",
        "fold_ratio,2.5,ratio", "fisher_p,3e-05,pvalue", "cdot_version,0.2.37,text",
        "label,F2 into F1,", "depth,1000,", "reps_n,5,count",
    ]
    facts = read_facts(path)
    assert facts["lod_pct"].fact_type == "percent" and facts["lod_pct"] == 0.42
    assert facts["n_samples"] == 56 and facts["n_samples"].fact_type == "count"
    assert facts["label"] == "F2 into F1" and facts["depth"] == 1000
    assert not (tmp_path / "lod.provenance.json").exists()


def test_explicit_type_beats_rule(tmp_path):
    path = FactsWriter(RULES).write(tmp_path / "f.csv", {"share_pct": Fraction(0.2)})
    assert rows(path) == ["share_pct,0.2,fraction"]


def test_values_a_rule_cannot_type_are_written_untyped(tmp_path):
    path = FactsWriter(RULES).write(tmp_path / "f.csv", {
        "ceiling_pct": ">20", "inf_pct": float("inf"), "n_flag": True, "x_pct": "1.5",
    })
    assert rows(path) == ["ceiling_pct,>20,", "inf_pct,inf,", "n_flag,True,", "x_pct,1.5,percent"]


def test_out_of_range_under_a_rule_raises_with_field_name(tmp_path):
    w = FactsWriter(RULES)
    with pytest.raises(FactTypeError, match="detect_rate: fraction must be between 0 and 1"):
        w.write(tmp_path / "f.csv", {"detect_rate": 1.3})
    with pytest.raises(FactTypeError, match="n_labs: count"):
        w.write(tmp_path / "f.csv", {"n_labs": 3.5})


@pytest.mark.parametrize("value", [None, float("nan"), np.float32("nan"), pd.NA, pd.NaT])
def test_missing_is_an_error_by_default(tmp_path, value):
    with pytest.raises(ValueError, match="x_pct has no value"):
        FactsWriter(RULES).write(tmp_path / "f.csv", {"x_pct": value})


def test_missing_skip_and_blank(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        path = FactsWriter(RULES, missing="skip").write(tmp_path / "a.csv", {"a_pct": None, "n_x": 3})
    assert rows(path) == ["n_x,3,count"]
    assert "a_pct has no value" in caplog.text
    path = FactsWriter(RULES, missing="blank").write(tmp_path / "b.csv", {"a_pct": float("nan"), "n_x": 3})
    assert rows(path) == ["a_pct,,", "n_x,3,count"]
    assert math.isnan(read_facts(path)["a_pct"])


def test_bad_missing_or_rule_type_is_rejected():
    with pytest.raises(ValueError, match="missing must be"):
        FactsWriter(missing="drop")
    with pytest.raises(FactTypeError, match="unknown type"):
        FactsWriter({"*_pct": "percentage"})
    with pytest.raises(FactTypeError, match="not a fact type"):
        FactsWriter({"*_pct": float})


def test_maybe_passes_missing_through_for_the_writer():
    assert Fraction.maybe(0.25) == 0.25 and Fraction.maybe(0.25).fact_type == "fraction"
    assert Fraction.maybe(None) is None
    assert math.isnan(Percent.maybe(float("nan")))
    with pytest.raises(FactTypeError):
        Fraction.maybe(1.3)


def test_provenance_tools_written_kept_or_removed(tmp_path):
    w = FactsWriter(RULES, tools={"clinvar": "2026-10"})
    path = w.write(tmp_path / "f.csv", {"n_x": 1})
    sidecar = tmp_path / "f.provenance.json"
    assert json.loads(sidecar.read_text())["tools"] == {"clinvar": "2026-10"}
    # tools=None: leave the old sidecar alone (a rewrite of another run's file).
    w.write(path, {"n_x": 2}, tools=None)
    assert sidecar.exists()
    # tools={} : this run has no provenance, so the stale one goes.
    FactsWriter(RULES, tools={}).write(path, {"n_x": 3})
    assert not sidecar.exists()


def test_type_for_can_be_overridden():
    class Paper(FactsWriter):
        def type_for(self, field, value=None):
            found = super().type_for(field, value)
            if found is None and isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                return Count
            return found

    w = Paper({"*_pct": Percent})
    assert w.typed({"indel_mismatch": 7, "mean": 2.5, "a_pct": 1}) == {"indel_mismatch": 7, "mean": 2.5, "a_pct": 1}
    assert w.typed({"indel_mismatch": 7})["indel_mismatch"].fact_type == "count"


def test_write_facts_refuses_none(tmp_path):
    with pytest.raises(ValueError, match="x has no value"):
        write_facts(tmp_path / "f.csv", x=None)


def test_read_facts_horizontal_and_bools(tmp_path):
    (tmp_path / "h.csv").write_text("a,n,label,ok\n0.5,3,hello,True\n")
    assert read_facts(tmp_path / "h.csv") == {"a": 0.5, "n": 3, "label": "hello", "ok": True}
    (tmp_path / "v.csv").write_text("field,value\nok,False\nlabel,hello\n")
    assert read_facts(tmp_path / "v.csv") == {"ok": False, "label": "hello"}


def test_read_facts_refuses_a_data_table_and_bad_types(tmp_path):
    (tmp_path / "t.csv").write_text("a,b\n1,2\n3,4\n")
    with pytest.raises(NotAFactsFile, match="2 data rows"):
        read_facts(tmp_path / "t.csv")
    (tmp_path / "bad.csv").write_text("field,value,type\nx,1.3,fraction\n")
    with pytest.raises(ConfigError, match="bad.csv:2: x: fraction"):
        read_facts(tmp_path / "bad.csv")


def test_read_facts_matches_what_templates_see(tmp_path):
    FactsWriter(RULES).write(tmp_path / "f.csv", {"a_pct": 1.5, "n_x": 2, "note": "1.10"})
    ns = load_facts(tmp_path)["f"]
    assert ns == read_facts(tmp_path / "f.csv")


def test_read_facts_horizontal_keeps_ints_beside_decimals(tmp_path):
    # Issue #56: a DataFrame row has one dtype, so 1732 came back as 1732.0.
    (tmp_path / "x.csv").write_text("n_a,b,c,mean_depth,empty,label\n3,7,0.5,1732,,x\n")
    got = read_facts(tmp_path / "x.csv")
    assert [type(got[k]) for k in ("n_a", "b", "c", "mean_depth", "label")] == \
        [int, int, float, int, str]
    assert got["mean_depth"] == 1732 and got["c"] == 0.5
    assert got["empty"] != got["empty"]          # NaN, as before
    assert dict(load_facts(tmp_path)["x"]) == got


def test_read_facts_horizontal_round_trips_through_facts_writer(tmp_path):
    # Issue #56: reading a horizontal CSV and writing it on must not change it.
    (tmp_path / "h.csv").write_text("mean_depth,frac\n1732,0.25\n")
    FactsWriter().write(tmp_path / "v.csv", read_facts(tmp_path / "h.csv"))
    assert (tmp_path / "v.csv").read_text() == "field,value,type\nmean_depth,1732,\nfrac,0.25,\n"


def test_read_facts_horizontal_floats_are_exact(tmp_path):
    # Issue #55: pandas 3.0's default parser can lose the last bit; a horizontal
    # float must equal its vertical counterpart (and Python's float()) exactly.
    values = ["0.34352875680455686", "0.15822784810126583", "1e-300", "-2.5e17"]
    (tmp_path / "h.csv").write_text(",".join(f"v{i}" for i in range(4)) + "\n"
                                    + ",".join(values) + "\n")
    (tmp_path / "v.csv").write_text("field,value\n"
                                    + "".join(f"v{i},{v}\n" for i, v in enumerate(values)))
    h, v = read_facts(tmp_path / "h.csv"), read_facts(tmp_path / "v.csv")
    assert h == v == {f"v{i}": float(x) for i, x in enumerate(values)}
