"""Deterministic Turtle order: one write changes only the lines of the nodes it adds (issue 81)."""
import difflib
import os
import subprocess
import sys

from rdflib import Graph
from rdflib.compare import isomorphic

BASE = "https://example.org/prov/"


def run(cwd, *args, seed=None):
    env = dict(os.environ)
    if seed is not None:
        env["PYTHONHASHSEED"] = str(seed)
    r = subprocess.run([sys.executable, "-m", "aiprov.provlog", "--base", BASE, *args], cwd=cwd,
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return r


def setup(tmp_path):
    run(tmp_path, "init")
    run(tmp_path, "agent", "--id", "bot", "--type", "ai", "--model", "m")
    run(tmp_path, "log", "--activity", "a1", "--agent", "bot", "--generated", "x.md")


def test_one_log_adds_lines_and_removes_none(tmp_path):
    setup(tmp_path)
    before = (tmp_path / "provenance.ttl").read_text().splitlines()
    run(tmp_path, "log", "--activity", "a2", "--agent", "bot")
    after = (tmp_path / "provenance.ttl").read_text().splitlines()
    removed = [d for d in difflib.unified_diff(before, after, lineterm="", n=0) if d.startswith("-") and not d.startswith("---")]
    assert removed == []
    assert any("activity/a2" in line for line in after)


def test_order_does_not_depend_on_hash_seed(tmp_path):
    setup(tmp_path)
    base = (tmp_path / "provenance.ttl").read_text()
    outs = []
    for seed in (1, 2, 3):
        (tmp_path / "provenance.ttl").write_text(base)
        run(tmp_path, "log", "--activity", "a2", "--agent", "bot", "--ended", "2026-01-01T00:00:00+00:00", seed=seed)
        text = "\n".join(l for l in (tmp_path / "provenance.ttl").read_text().splitlines() if "recordedAtTime" not in l)
        outs.append(text)
    assert outs[0] == outs[1] == outs[2]


def test_resave_is_idempotent_and_isomorphic(tmp_path):
    setup(tmp_path)
    path = tmp_path / "provenance.ttl"
    g = Graph().parse(path)
    from aiprov.provlog import _register_stable_turtle  # noqa: F401  (registers the plugin on import)
    first = g.serialize(format="aiprov-turtle")
    second = Graph().parse(data=first, format="turtle").serialize(format="aiprov-turtle")
    assert first == second
    assert isomorphic(g, Graph().parse(data=first, format="turtle"))
