"""Refusals record every gate that stops a step, not only the human-only rungs (issues 22, 71)."""
import os
import pathlib
import shutil
import subprocess
import sys

from rdflib import RDF, Graph, Namespace

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "example-graph.ttl"
REFUSALS = ROOT / "tests" / "fixtures" / "refusal-tool-permission.ttl"
BAD = ROOT / "tests" / "fixtures" / "refusal-bad.ttl"
BASE = "https://example.org/prov/"
AIPROV = Namespace("https://w3id.org/aiprov/ns#")


def run(args, cwd, actor=""):
    return subprocess.run([sys.executable, "-m", "aiprov.provlog", "--base", BASE, *args], cwd=cwd,
                          capture_output=True, text=True, env={**os.environ, "PROV_ACTOR": actor}, check=False)


def graph(tmp_path):
    shutil.copy(FIX, tmp_path / "provenance.ttl")
    return tmp_path / "provenance.ttl"


def load(ttl):
    g = Graph()
    g.parse(ttl, format="turtle")
    return g


def one(g, term):
    return [s for s in g.subjects(RDF.type, AIPROV.Refusal) if str(s).endswith("/" + term)]


def test_the_three_kinds_and_a_legacy_record_validate(tmp_path):
    """A denied call, an ask rule and a classifier verdict validate, as does a refusal written before the kinds."""
    shutil.copy(REFUSALS, tmp_path / "provenance.ttl")
    r = run(["validate"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    for line in ("refusals naming neither the refused agent nor the refusing gate: 0",
                 "human-only-rung refusals without the rung that was requested: 0",
                 "refusals of another kind that carry a ladder rung: 0",
                 "refusals stating a kind outside aiprov:RefusalKinds: 0"):
        assert line in r.stdout, r.stdout
    # a refusal without a kind reads as human-only-rung, so the count is complete
    assert "refusals recorded: 4 (classifier 1, guardrail 1, human-only-rung 1, tool-permission 1)" in r.stdout


def test_report_counts_the_refusals_per_kind(tmp_path):
    shutil.copy(REFUSALS, tmp_path / "provenance.ttl")
    r = run(["report"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "refusals:           4" in r.stdout
    assert "-- refusals per kind" in r.stdout
    for kind in ("classifier", "guardrail", "human-only-rung", "tool-permission"):
        assert any(line.split() == [kind, "1"] for line in r.stdout.splitlines()), (kind, r.stdout)


def test_legacy_refusals_keep_the_report_line_they_had(tmp_path):
    """A graph whose refusals state no kind gets the old line and no invented per-kind breakdown."""
    ttl = graph(tmp_path)
    with open(ttl, "a", encoding="utf-8") as fh:            # the shape provlog wrote before the kinds existed
        fh.write('\n<https://example.org/prov/refusal/claim-c9-20260101T090000000000Z> a aiprov:Refusal ;\n'
                 '    aiprov:refusedStep "claim" ; aiprov:refusedTarget "c9" ;\n'
                 '    aiprov:refusedRung "human-read" ;\n'
                 '    aiprov:refusedAgent <https://example.org/prov/agent/model-x> ;\n'
                 '    aiprov:refusedAtTime "2026-01-01T09:00:00Z"^^xsd:dateTime .\n')
    assert run(["validate"], tmp_path).returncode == 0
    r = run(["report"], tmp_path)
    assert "refusals:           1" in r.stdout
    assert "refusals per kind" not in r.stdout


def test_refusal_command_writes_a_denied_call_and_nothing_else(tmp_path):
    ttl = graph(tmp_path)
    before = load(ttl)
    r = run(["refusal", "--kind", "tool-permission", "--step", "call",
             "--target", "Bash(git push origin main)", "--agent", "model-x", "--by", "vendor-tool",
             "--rule", "workspace: no-push", "--reason", "the workspace allows local commits, not pushes",
             "--id", "denied-push-1"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    after = load(ttl)
    new = set(after) - set(before)
    assert not (set(before) - set(after))
    node = next(iter(new))[0]
    assert str(node).endswith("/refusal/denied-push-1")
    assert {s for s, _, _ in new} == {node}
    props = {str(p): str(o) for p, o in after.predicate_objects(node)}
    assert props[str(AIPROV.refusalKind)] == "tool-permission"
    assert props[str(AIPROV.refusedStep)] == "call"
    assert props[str(AIPROV.refusedTarget)] == "Bash(git push origin main)"
    assert props[str(AIPROV.refusalRule)] == "workspace: no-push"
    assert props[str(AIPROV.refusalReason)].startswith("the workspace allows")
    assert props[str(AIPROV.refusedBy)].endswith("/agent/vendor-tool")
    assert props[str(AIPROV.refusedAgent)].endswith("/agent/model-x")
    assert str(AIPROV.refusedRung) not in props          # a denied call carries no ladder rung
    assert run(["validate"], tmp_path).returncode == 0


def test_refusal_command_defaults_the_refused_agent_to_the_actor(tmp_path):
    ttl = graph(tmp_path)
    r = run(["refusal", "--kind", "guardrail", "--step", "command", "--target", "git push",
             "--by", "vendor-tool", "--rule", "ask-rule: Bash(git push *)",
             "--reason", "the owner was not available", "--id", "no-owner"], tmp_path, actor="model-x")
    assert r.returncode == 0, r.stdout + r.stderr
    g = load(ttl)
    node = next(iter(one(g, "no-owner")), None)
    assert node is not None
    assert [str(o).endswith("/agent/model-x") for o in g.objects(node, AIPROV.refusedAgent)] == [True]


def test_refusal_command_needs_the_gate(tmp_path):
    """Without --by there is no gate, so the record would say somebody was stopped by nobody."""
    ttl = graph(tmp_path)
    before = ttl.read_bytes()
    r = run(["refusal", "--kind", "tool-permission", "--step", "call", "--target", "Bash(git push)",
             "--agent", "model-x"], tmp_path)
    assert r.returncode != 0 and "--by" in r.stdout + r.stderr
    assert ttl.read_bytes() == before


def test_refusal_command_refuses_a_rung_on_another_kind(tmp_path):
    ttl = graph(tmp_path)
    before = ttl.read_bytes()
    r = run(["refusal", "--kind", "tool-permission", "--step", "call", "--target", "Bash(git push)",
             "--by", "vendor-tool", "--agent", "model-x", "--rung", "human-read"], tmp_path)
    assert r.returncode != 0 and "human-only-rung" in r.stdout + r.stderr
    assert ttl.read_bytes() == before


def test_refusal_command_refuses_a_multi_line_reason(tmp_path):
    ttl = graph(tmp_path)
    before = ttl.read_bytes()
    r = run(["refusal", "--kind", "classifier", "--step", "call", "--target", "fetch",
             "--by", "vendor-tool", "--agent", "model-x", "--reason", "declined\nsecond line"], tmp_path)
    assert r.returncode != 0 and "one line" in r.stdout + r.stderr
    assert ttl.read_bytes() == before


def test_refusal_command_records_a_human_only_rung_too(tmp_path):
    """One call site for every refusal: the wrapper does not have to switch commands per gate."""
    ttl = graph(tmp_path)
    r = run(["refusal", "--kind", "human-only-rung", "--step", "promote", "--target", "src1",
             "--rung", "lit-read", "--agent", "model-x", "--id", "refused-promote"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    g = load(ttl)
    node = next(iter(one(g, "refused-promote")), None)
    assert node is not None
    assert str(g.value(node, AIPROV.refusedRung)) == "human-read"      # the legacy alias normalizes
    assert str(g.value(node, AIPROV.refusalKind)) == "human-only-rung"
    assert run(["validate"], tmp_path).returncode == 0


def test_refusal_command_of_a_human_only_rung_needs_its_rung(tmp_path):
    ttl = graph(tmp_path)
    before = ttl.read_bytes()
    r = run(["refusal", "--kind", "human-only-rung", "--step", "claim", "--target", "c1",
             "--agent", "model-x"], tmp_path)
    assert r.returncode != 0 and "--rung" in r.stdout + r.stderr
    assert ttl.read_bytes() == before


def test_record_refusals_marks_the_kind(tmp_path):
    """The human-only path writes the same kind as the new command, so a reader needs no special case."""
    ttl = graph(tmp_path)
    r = run(["claim", "--id", "c1", "--text", "t", "--parent", "draft-1", "--agent", "model-x",
             "--state", "human-read", "--record-refusals"], tmp_path)
    assert r.returncode != 0 and "REFUSED" in r.stdout + r.stderr
    g = load(ttl)
    refusals = list(g.subjects(RDF.type, AIPROV.Refusal))
    assert len(refusals) == 1
    assert str(g.value(refusals[0], AIPROV.refusalKind)) == "human-only-rung"
    assert run(["validate"], tmp_path).returncode == 0


def test_validate_fails_every_malformed_refusal_and_names_it(tmp_path):
    shutil.copy(BAD, tmp_path / "provenance.ttl")
    r = run(["validate"], tmp_path)
    out = r.stdout
    assert r.returncode != 0, out
    expected = {
        "refusals without a step suitable for their kind: 2": ("wrong-step", "no-step"),
        "refusals stating a kind outside aiprov:RefusalKinds: 1": ("unknown-kind",),
        "refusals naming neither the refused agent nor the refusing gate: 1": ("no-gate",),
        "human-only-rung refusals without the rung that was requested: 1": ("wrong-step",),
        "refusals of another kind that carry a ladder rung: 1": ("rung-on-a-call",),
        "human-only rung refusals attributed to a registered human: 1": ("human-refused",),
        "refusal reasons that are not one line: 1": ("multi-line-reason",),
    }
    for line, nodes in expected.items():
        assert line in out, out
        for n in nodes:
            assert n in out, (n, out)
    # a refusal that names neither a rule nor a reason is a warning, never a failure
    assert "[WARN] refusals of another kind with neither a rule nor a reason: 1" in out
