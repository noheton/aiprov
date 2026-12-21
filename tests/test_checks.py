"""Checks: questions put per claim and source section, answered by humans only (issue 5)."""
import os
import pathlib
import shutil
import subprocess
import sys

from rdflib import PROV, RDF, Graph, Namespace, URIRef

AIPROV = Namespace("https://w3id.org/aiprov/ns#")

BASE = "https://example.org/prov/"
ROOT = pathlib.Path(__file__).resolve().parent.parent


def run(args, cwd):
    return subprocess.run([sys.executable, "-m", "aiprov.provlog", "--base", BASE, *args], cwd=cwd,
                          capture_output=True, text=True, env={**os.environ, "PROV_ACTOR": ""}, check=False)


def setup(tmp_path):
    assert run(["init"], tmp_path).returncode == 0
    assert run(["agent", "--id", "anna", "--type", "human", "--name", "Anna"], tmp_path).returncode == 0
    assert run(["agent", "--id", "bot", "--type", "ai", "--model", "m", "--provider", "p", "--acted-on-behalf-of", "anna"], tmp_path).returncode == 0
    assert run(["log", "--activity", "a1", "--pass", "authoring", "--agent", "bot", "--label", "x"], tmp_path).returncode == 0
    r = run(["claim", "--id", "c1", "--text", "t", "--parent", "a1", "--agent", "bot", "--state", "unverified"], tmp_path)
    assert r.returncode == 0, r.stderr
    (tmp_path / "src.txt").write_text("the source's full text")
    r = run(["source", "--id", "s1", "--url", "https://example.org/s", "--vendor", "src.txt", "--agent", "bot"], tmp_path)
    assert r.returncode == 0, r.stderr
    (tmp_path / "q.txt").write_text("the demonstrated passage 9f2c7")
    r = run(["check", "--id", "k1", "--claim", "c1", "--source", "s1", "--parent", "a1", "--locator", "sec 2",
             "--question", "Does it say so?", "--excerpt-file", "q.txt", "--agent", "bot"], tmp_path)
    assert r.returncode == 0, r.stderr


def test_prepare_answer_and_gate(tmp_path):
    setup(tmp_path)
    assert run(["validate"], tmp_path).returncode == 0
    assert "9f2c7" not in (tmp_path / "provenance.ttl").read_text()
    assert run(["promote", "--id", "c1", "--to", "human-read", "--agent", "anna"], tmp_path).returncode != 0
    r = run(["answer", "--check", "k1", "--answer", "yes", "--agent", "bot"], tmp_path)
    assert r.returncode != 0
    assert run(["answer", "--check", "k1", "--answer", "yes", "--agent", "anna"], tmp_path).returncode == 0
    assert run(["answer", "--check", "k1", "--answer", "no", "--agent", "anna"], tmp_path).returncode != 0
    assert run(["promote", "--id", "c1", "--to", "human-read", "--agent", "anna"], tmp_path).returncode == 0
    assert run(["validate"], tmp_path).returncode == 0


def test_partly_blocks_promotion(tmp_path):
    setup(tmp_path)
    assert run(["answer", "--check", "k1", "--answer", "partly", "--agent", "anna"], tmp_path).returncode == 0
    assert run(["promote", "--id", "c1", "--to", "human-read", "--agent", "anna"], tmp_path).returncode != 0


def test_check_names_the_preparation_activity(tmp_path):
    """The issue's property list: the check carries prov:wasGeneratedBy to the preparation activity."""
    setup(tmp_path)
    g = Graph()
    g.parse(tmp_path / "provenance.ttl", format="turtle")
    c = URIRef(BASE + "check/k1")
    assert (c, PROV.wasGeneratedBy, URIRef(BASE + "activity/a1")) in g


def test_r6_and_the_require_checks_flag(tmp_path):
    """Legacy promotions without checks only warn; once the graph sets --require-checks they fail."""
    setup(tmp_path)
    assert run(["promote", "--id", "c1", "--to", "human-read", "--agent", "anna"], tmp_path).returncode != 0
    # k1 is open: remove it from the picture by answering yes, then prepare a SECOND claim with no checks at all
    assert run(["answer", "--check", "k1", "--answer", "yes", "--agent", "anna"], tmp_path).returncode == 0
    assert run(["promote", "--id", "c1", "--to", "human-read", "--agent", "anna"], tmp_path).returncode == 0
    r = run(["log", "--activity", "a2", "--pass", "authoring", "--agent", "bot", "--label", "y"], tmp_path)
    assert r.returncode == 0, r.stderr
    r = run(["claim", "--id", "c2", "--text", "t2", "--parent", "a2", "--agent", "bot", "--state", "unverified"], tmp_path)
    assert r.returncode == 0, r.stderr
    r = run(["promote", "--id", "c2", "--to", "human-read", "--agent", "anna"], tmp_path)
    assert r.returncode == 0, r.stderr          # legacy graph: no checks, no failure
    v = run(["validate"], tmp_path)
    assert v.returncode == 0, v.stdout + v.stderr
    line = [x for x in v.stdout.splitlines() if "human-only rung without any check" in x]
    assert line and line[0].startswith("[WARN]") and ": 1" in line[0], v.stdout
    r = run(["migrate", "--require-checks"], tmp_path)
    assert r.returncode == 0, r.stderr + r.stdout
    v = run(["validate"], tmp_path)
    assert v.returncode != 0
    line = [x for x in v.stdout.splitlines() if "human-only rung without any check" in x]
    assert line and line[0].startswith("[FAIL]") and "--require-checks" in line[0], v.stdout
    r = run(["claim", "--id", "c3", "--text", "t3", "--parent", "a2", "--agent", "bot", "--state", "unverified"], tmp_path)
    assert r.returncode == 0, r.stderr
    r = run(["promote", "--id", "c3", "--to", "human-read", "--agent", "anna"], tmp_path)
    assert r.returncode != 0 and "--require-checks" in (r.stdout + r.stderr)


def test_promote_refuses_a_check_whose_source_is_not_vendored(tmp_path):
    """R6 reads the vendoredFile property (settle point 1), never the deprecated rung."""
    setup(tmp_path)
    r = run(["source", "--id", "s2", "--url", "https://example.org/s2", "--agent", "bot"], tmp_path)
    assert r.returncode == 0, r.stderr
    (tmp_path / "q2.txt").write_text("quote2")
    r = run(["check", "--id", "k2", "--claim", "c1", "--source", "s2", "--parent", "a1", "--locator", "sec 1",
             "--question", "And here?", "--excerpt-file", "q2.txt", "--agent", "bot"], tmp_path)
    assert r.returncode == 0, r.stderr
    assert run(["answer", "--check", "k1", "--answer", "yes", "--agent", "anna"], tmp_path).returncode == 0
    assert run(["answer", "--check", "k2", "--answer", "yes", "--agent", "anna"], tmp_path).returncode == 0
    r = run(["promote", "--id", "c1", "--to", "human-read", "--agent", "anna"], tmp_path)
    assert r.returncode != 0 and "no vendored copy" in (r.stdout + r.stderr)
    v = run(["validate"], tmp_path)
    line = [x for x in v.stdout.splitlines() if x.startswith("[WARN]") and "source has no vendored file" in x]
    assert line, v.stdout


def test_fixture_catches_the_refused_and_malformed_cases(tmp_path):
    """The acceptance fixture: a prepared, an answered and an AI-refused check, plus the malformed,
    the open and the unvendored case. validate fails and names the nodes."""
    shutil.copy(ROOT / "tests" / "fixtures" / "check-bad.ttl", tmp_path / "provenance.ttl")
    r = run(["validate"], tmp_path)
    assert r.returncode != 0
    out = r.stdout + r.stderr
    for expected in ("checks without claim, source, excerpt hash, question or answer: 1",
                     "checks answered by anyone but a registered human, or with an unknown answer: 1",
                     "checks of claims at a human-only rung not answered yes: 1",
                     "checks of claims at a human-only rung whose source has no vendored file: 0",
                     "checks whose source has no vendored file: 1",
                     "claims at a human-only rung without any check: 0",
                     "check answered by a non-human: https://example.org/prov/check/k-ai",
                     "malformed check: https://example.org/prov/check/k-bad"):
        assert expected in out, out


def test_answer_refusal_is_recorded(tmp_path):
    """`answer --record-refusals` keeps the refused attempt in the graph (aiprov:Refusal, step answer)."""
    setup(tmp_path)
    r = run(["answer", "--check", "k1", "--answer", "yes", "--agent", "bot", "--record-refusals"], tmp_path)
    assert r.returncode != 0
    g = Graph()
    g.parse(tmp_path / "provenance.ttl", format="turtle")
    refusals = list(g.subjects(RDF.type, AIPROV.Refusal))
    assert refusals
    assert any(str(next(g.objects(r_, AIPROV.refusedStep), "")) == "answer" for r_ in refusals)
    # and the recorded refusal validates: `answer` is one of the human-only steps (issue 5, 71)
    v = run(["validate"], tmp_path)
    assert v.returncode == 0, v.stdout + v.stderr
    assert not [x for x in v.stdout.splitlines() if x.startswith("[FAIL]")], v.stdout


def test_a_source_at_the_deprecated_rung_counts_as_vendored(tmp_path):
    """Settle point 1: R6 reads the vendoredFile property and, during the deprecation period, the old
    source-vendored rung — an unmigrated graph needs no second rewrite."""
    setup(tmp_path)
    g = Graph()
    g.parse(tmp_path / "provenance.ttl", format="turtle")
    s1 = URIRef(BASE + "source/s1")
    g.remove((s1, AIPROV.vendoredFile, None))  # the unmigrated graph has no vendoredFile triples
    g.remove((s1, AIPROV.verificationState, None))
    g.add((s1, AIPROV.verificationState, URIRef(BASE + "verification/source-vendored")))
    g.serialize(tmp_path / "provenance.ttl", format="turtle")
    assert run(["answer", "--check", "k1", "--answer", "yes", "--agent", "anna"], tmp_path).returncode == 0
    r = run(["promote", "--id", "c1", "--to", "human-read", "--agent", "anna"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr   # the rung is the vendoring evidence during migration
    v = run(["validate"], tmp_path)
    line = [x for x in v.stdout.splitlines() if "source has no vendored file" in x]
    assert line and line[0].startswith("[ OK ]"), v.stdout
    old = [x for x in v.stdout.splitlines() if "deprecated rung source-vendored" in x]
    assert old and old[0].startswith("[WARN]"), v.stdout


def test_report_counts_checks_and_the_median_span(tmp_path):
    setup(tmp_path)
    assert run(["answer", "--check", "k1", "--answer", "yes", "--agent", "anna"], tmp_path).returncode == 0
    (tmp_path / "q2.txt").write_text("quote2")
    r = run(["check", "--id", "k2", "--claim", "c1", "--source", "s1", "--parent", "a1", "--locator", "sec 3",
             "--question", "And this?", "--excerpt-file", "q2.txt", "--agent", "bot"], tmp_path)
    assert r.returncode == 0, r.stderr
    assert run(["answer", "--check", "k2", "--answer", "partly", "--agent", "anna"], tmp_path).returncode == 0
    r = run(["report"], tmp_path)
    assert r.returncode == 0, r.stderr
    out = r.stdout + r.stderr
    assert "-- checks --" in out
    assert "2 checks, 2 answered" in out
    assert "(yes 1, partly 1, median preparation -> answer" in out
