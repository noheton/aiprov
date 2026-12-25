"""`source --vendor` without --state keeps the existing rung (issue 76)."""
import os
import pathlib
import subprocess
import sys

from rdflib import Graph, URIRef, Namespace

BASE = "https://example.org/prov/"
AIPROV = Namespace("https://w3id.org/aiprov/ns#")


def run(args, cwd):
    return subprocess.run([sys.executable, "-m", "aiprov.provlog", "--base", BASE, *args], cwd=cwd,
                          capture_output=True, text=True, env={**os.environ, "PROV_ACTOR": ""}, check=False)


def rung(d, sid):
    g = Graph(); g.parse(d / "provenance.ttl", format="turtle")
    return str(g.value(URIRef(f"{BASE}source/{sid}"), AIPROV.verificationState)).rsplit("/", 1)[-1]


def has_vendored(d, sid):
    g = Graph(); g.parse(d / "provenance.ttl", format="turtle")
    return (URIRef(f"{BASE}source/{sid}"), AIPROV.vendoredFile, None) in g


def test_vendor_without_state_keeps_the_existing_rung(tmp_path):
    (tmp_path / "copy.txt").write_text("vendored copy")
    r = run(["source", "--id", "kept", "--state", "reference-resolved"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    r = run(["source", "--id", "kept", "--vendor", "copy.txt"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert has_vendored(tmp_path, "kept")
    assert rung(tmp_path, "kept") == "reference-resolved"


def test_vendor_keeps_a_human_rung_without_granting_one(tmp_path):
    (tmp_path / "copy.txt").write_text("vendored copy")
    assert run(["source", "--id", "h"], tmp_path).returncode == 0
    p = tmp_path / "provenance.ttl"
    p.write_text(p.read_text(encoding="utf-8").replace("verification/unverified", "verification/human-verified"),
                 encoding="utf-8")
    assert rung(tmp_path, "h") == "human-verified"
    r = run(["source", "--id", "h", "--vendor", "copy.txt"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert rung(tmp_path, "h") == "human-verified"
    # an explicit human-only --state from a non-human stays refused
    assert run(["source", "--id", "n", "--state", "human-verified"], tmp_path).returncode != 0


def test_new_source_without_state_is_unverified(tmp_path):
    (tmp_path / "copy.txt").write_text("vendored copy")
    assert run(["source", "--id", "new", "--vendor", "copy.txt"], tmp_path).returncode == 0
    assert rung(tmp_path, "new") == "unverified"


def _legacy(d, sid, alias):
    p = d / "provenance.ttl"
    p.write_text(p.read_text(encoding="utf-8").replace("verification/unverified", f"verification/{alias}"),
                 encoding="utf-8")
    assert str(Graph().parse(p, format="turtle").value(URIRef(f"{BASE}source/{sid}"), AIPROV.verificationState)
               ).endswith(f"/{alias}")


def _inproc(monkeypatch, d, args):
    from aiprov import provlog
    monkeypatch.chdir(d)
    monkeypatch.setattr(provlog, "_fetch_doi",
                        lambda doi: {"title": "T", "year": 2020, "container": "J", "source_api": "mock"})
    monkeypatch.setattr(sys, "argv", ["provlog", "--base", BASE, *args])
    provlog.main()


def test_legacy_alias_rung_survives_vendor_and_verify(tmp_path, monkeypatch):
    (tmp_path / "copy.txt").write_text("vendored copy")
    for alias, canon in (("retrieved", "reference-resolved"), ("human-read", "human-verified")):
        sid = "s-" + alias
        assert run(["source", "--id", sid], tmp_path).returncode == 0
        _legacy(tmp_path, sid, alias)
        _inproc(monkeypatch, tmp_path, ["source", "--id", sid, "--vendor", "copy.txt"])
        assert rung(tmp_path, sid) == alias  # --vendor leaves the stored node untouched
        _inproc(monkeypatch, tmp_path, ["source", "--id", sid, "--doi", "10.1/x", "--verify"])
        assert rung(tmp_path, sid) == canon  # --verify canonicalizes, never raises, never lowers or raises the rung
        assert has_vendored(tmp_path, sid)
