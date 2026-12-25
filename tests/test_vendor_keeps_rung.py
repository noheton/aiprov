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
