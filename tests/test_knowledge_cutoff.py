"""knowledgeCutoff keeps the precision of the model card with a valid datatype (issue 90)."""
import os
import pathlib
import subprocess
import sys

import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import XSD

BASE = "https://example.org/prov/"
AIPROV = Namespace("https://w3id.org/aiprov/ns#")
AGENT = URIRef(BASE + "agent/m1")


def run(args, cwd):
    return subprocess.run([sys.executable, "-m", "aiprov.provlog", "--base", BASE, *args], cwd=cwd,
                          capture_output=True, text=True, env={**os.environ, "PROV_ACTOR": ""}, check=False)


def register(tmp_path, cutoff):
    assert run(["init"], tmp_path).returncode == 0
    return run(["agent", "--id", "m1", "--type", "ai", "--knowledge-cutoff", cutoff], tmp_path)


def cutoff_of(tmp_path):
    import rdflib
    g = Graph()
    rdflib.NORMALIZE_LITERALS = False  # read the file as written; the test process must not normalise either
    g.parse(tmp_path / "provenance.ttl", format="turtle")
    return list(g.objects(AGENT, AIPROV.knowledgeCutoff))


def with_raw_cutoff(tmp_path, lexical, datatype):
    """A graph that holds a cutoff literal as written by hand or by an older provlog."""
    assert run(["init"], tmp_path).returncode == 0
    assert run(["agent", "--id", "m1", "--type", "ai"], tmp_path).returncode == 0
    with open(tmp_path / "provenance.ttl", "a", encoding="utf-8") as f:
        f.write(f'\n<{AGENT}> <{AIPROV.knowledgeCutoff}> "{lexical}"^^<{datatype}> .\n')


def test_month_is_stored_as_gyearmonth(tmp_path):
    r = register(tmp_path, "2026-06")
    assert r.returncode == 0, r.stdout + r.stderr
    (lit,) = cutoff_of(tmp_path)
    assert lit.datatype == XSD.gYearMonth and str(lit) == "2026-06"


def test_day_is_stored_as_date(tmp_path):
    r = register(tmp_path, "2026-06-15")
    assert r.returncode == 0, r.stdout + r.stderr
    (lit,) = cutoff_of(tmp_path)
    assert lit.datatype == XSD.date and str(lit) == "2026-06-15"


@pytest.mark.parametrize("bad", ["2026-6", "2026", "junk", "2026-13", "2026-02-30", "2026-06-1", "June 2026"])
def test_other_forms_are_refused(tmp_path, bad):
    r = register(tmp_path, bad)
    assert r.returncode != 0 and "REFUSED" in (r.stdout + r.stderr), r.stdout + r.stderr
    assert cutoff_of(tmp_path) == []


def test_valid_graph_validates_without_warning(tmp_path):
    assert register(tmp_path, "2026-06").returncode == 0
    v = run(["validate"], tmp_path)
    assert v.returncode == 0 and "Invalid isoformat" not in v.stderr, v.stdout + v.stderr
    assert "knowledgeCutoff" in v.stdout and "[ OK ]" in [ln for ln in v.stdout.splitlines() if "knowledgeCutoff" in ln][0][:6]


@pytest.mark.parametrize("lexical,datatype", [
    ("junk", XSD.date), ("2026-13", XSD.gYearMonth), ("2026-02-30", XSD.date), ("2026-06-15", XSD.gYearMonth)])
def test_validate_fails_an_invalid_lexical_form(tmp_path, lexical, datatype):
    with_raw_cutoff(tmp_path, lexical, datatype)
    v = run(["validate"], tmp_path)
    line = [ln for ln in v.stdout.splitlines() if "knowledgeCutoff" in ln]
    assert v.returncode == 1 and line and line[0].startswith("[FAIL]"), v.stdout + v.stderr


def test_validate_warns_about_the_legacy_ill_typed_month(tmp_path):
    with_raw_cutoff(tmp_path, "2026-06", XSD.date)
    v = run(["validate"], tmp_path)
    warn = [ln for ln in v.stdout.splitlines() if "knowledgeCutoff" in ln and ln.startswith("[WARN]")]
    assert v.returncode == 0 and warn and "migrate" in warn[0], v.stdout + v.stderr


def test_migrate_retypes_the_legacy_month_and_is_idempotent(tmp_path):
    with_raw_cutoff(tmp_path, "2026-06", XSD.date)
    m = run(["migrate"], tmp_path)
    assert m.returncode == 0, m.stdout + m.stderr
    (lit,) = cutoff_of(tmp_path)
    assert lit.datatype == XSD.gYearMonth and str(lit) == "2026-06"
    v = run(["validate"], tmp_path)
    assert v.returncode == 0 and "Invalid isoformat" not in v.stderr and "[WARN] knowledgeCutoff" not in v.stdout
    snap = (tmp_path / "provenance.ttl").read_bytes()
    assert run(["migrate"], tmp_path).returncode == 0
    assert (tmp_path / "provenance.ttl").read_bytes() == snap


def test_migrate_leaves_a_junk_literal_alone(tmp_path):
    with_raw_cutoff(tmp_path, "junk", XSD.date)
    assert run(["migrate"], tmp_path).returncode == 0
    (lit,) = cutoff_of(tmp_path)
    assert lit == Literal("junk", datatype=XSD.date)


def test_merge_keeps_a_legacy_month_as_written(tmp_path):
    """A shard parsed for merge must not turn "2026-06"^^xsd:date into "2026-06-01" (invented day, unequal literal)."""
    import shutil
    main = tmp_path / "main"; main.mkdir()
    with_raw_cutoff(main, "2026-06", XSD.date)
    shard = tmp_path / "shard"; shard.mkdir()
    shutil.copy(main / "provenance.ttl", shard / "provenance.ttl")
    assert run(["log", "--activity", "s1", "--agent", "m1"], shard).returncode == 0
    m = run(["merge", "--from", str(shard / "provenance.ttl")], main)
    assert m.returncode == 0, m.stdout + m.stderr
    assert sorted(str(x) for x in cutoff_of(main)) == ["2026-06"]
