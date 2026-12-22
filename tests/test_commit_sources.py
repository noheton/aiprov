"""Commit of the installed package from PEP 610 records, the export-subst value and archive URLs (issue 82)."""
import json
import subprocess

from aiprov.provlog import _commit_from_install

SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER = "f" * 40
URL = "https://github.com/noheton/aiprov/archive/%s.tar.gz"


def rec(**kw):
    return json.dumps(kw)


def test_vcs_info_wins_over_everything():
    r = rec(url=URL % OTHER, vcs_info={"vcs": "git", "commit_id": SHA})
    assert _commit_from_install(r, OTHER) == SHA


def test_embedded_value_beats_the_url():
    assert _commit_from_install(rec(url=URL % OTHER, archive_info={}), SHA) == SHA


def test_archive_url_tar_and_zip():
    assert _commit_from_install(rec(url=URL % SHA, archive_info={})) == SHA
    assert _commit_from_install(rec(url="https://github.com/noheton/aiprov/archive/%s.zip" % SHA, archive_info={})) == SHA


def test_foreign_or_branch_urls_stay_unknown():
    for url in ("https://github.com/someone/aiprov/archive/%s.tar.gz" % SHA,
                "https://example.org/noheton/aiprov/archive/%s.tar.gz" % SHA,
                "https://github.com/noheton/aiprov/archive/main.tar.gz",
                "https://github.com/noheton/aiprov/archive/%s.tar.gz.evil" % SHA):
        assert _commit_from_install(rec(url=url, archive_info={})) == "unknown"


def test_unsubstituted_placeholder_is_unknown():
    assert _commit_from_install(None, "$Format:%H$") == "unknown"
    assert _commit_from_install(rec(archive_info={}), "") == "unknown"


def test_malformed_or_missing_record():
    for raw in (None, "", "{not json", "[]", "null"):
        assert _commit_from_install(raw) == "unknown"


def test_export_subst_round_trip(tmp_path):
    """git archive substitutes the placeholder, as GitHub archives do."""
    def git(*a):
        return subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=x", *a], cwd=tmp_path,
                              capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q")
    (tmp_path / "_commit.py").write_text('COMMIT = "$Format:%H$"\n')
    (tmp_path / ".gitattributes").write_text("_commit.py export-subst\n")
    git("add", ".")
    git("commit", "-qm", "i")
    head = git("rev-parse", "HEAD")
    out = subprocess.run(["git", "archive", "HEAD", "_commit.py"], cwd=tmp_path, capture_output=True, check=True).stdout
    assert head.encode() in out
