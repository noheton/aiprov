"""scripts/zenodo_release.py against a mocked Zenodo API (no network, no token) and static checks of the workflow."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("zenodo_release", ROOT / "scripts" / "zenodo_release.py")
zr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(zr)

HOST = zr.HOST
TOKEN = "secret-token-value-123"


class FakeZenodo:
    """Just enough of the deposit API: records, versions, depositions, newversion, files, publish."""

    def __init__(self, versions=(("0.1.0", 101), ("0.2.0", 102)), drafts=(), fail=None, bad_md5=False,
                 conceptdoi=zr.CONCEPT_DOI, publish_lost=False):
        self.published = [{"id": i, "version": v, "doi": f"10.5281/zenodo.{i}"} for v, i in versions]
        self.deps = {}
        self.next_id = 200
        for d in drafts:
            self.deps[d["id"]] = self._dep(d["id"], d.get("version"), d.get("submitted", False))
            if "state" in d:
                self.deps[d["id"]]["state"] = d["state"]
        self.fail, self.bad_md5, self.conceptdoi, self.publish_lost = fail or {}, bad_md5, conceptdoi, publish_lost
        self.calls = []

    def _dep(self, id, version, submitted=False):
        return {"id": id, "conceptrecid": zr.CONCEPT_RECID, "submitted": submitted,
                "state": "done" if submitted else "inprogress", "metadata": {"version": version}, "files": [],
                "links": {"self": f"{HOST}/deposit/depositions/{id}", "bucket": f"{HOST}/files/b{id}"}}

    def __call__(self, method, url, headers, body):
        path = url.replace(HOST, "").split("?")[0]
        self.calls.append((method, path, "Authorization" in headers))
        for (m, frag), status in self.fail.items():
            if m == method and frag in path:
                return status, {}, b'{"message": "boom"}'
        ok = lambda obj, status=200: (status, {}, json.dumps(obj).encode())
        if method == "GET" and path.startswith("/records/") and path.endswith("/versions"):
            hits = [{"id": p["id"], "doi": p["doi"], "metadata": {"version": p["version"]},
                     "files": [{"checksum": "md5:" + "0" * 32}]} for p in reversed(self.published)]
            return ok({"hits": {"hits": hits, "total": len(hits)}})
        if method == "GET" and path.startswith("/records/"):
            return ok({"id": self.published[-1]["id"], "conceptrecid": zr.CONCEPT_RECID})
        if method == "GET" and path == "/deposit/depositions":
            # like the real listing: status=draft also returns submitted entries (published records, open edits)
            return ok(list(self.deps.values()))
        m = re.fullmatch(r"/deposit/depositions/(\d+)/actions/newversion", path)
        if m and method == "POST":
            if int(m[1]) != self.published[-1]["id"]:
                return 404, {}, b"{}"
            nid, self.next_id = self.next_id, self.next_id + 1
            dep = self._dep(nid, self.published[-1]["version"])
            dep["files"] = [{"id": "old", "filename": "old.zip", "checksum": "md5:" + "1" * 32,
                             "links": {"self": f"{HOST}/deposit/depositions/{nid}/files/old"}}]
            self.deps[nid] = dep
            return ok({"links": {"latest_draft": dep["links"]["self"]}}, 201)
        m = re.fullmatch(r"/deposit/depositions/(\d+)/actions/publish", path)
        if m and method == "POST":
            dep = self.deps[int(m[1])]
            dep.update(state="done", submitted=True, doi=f"10.5281/zenodo.{dep['id']}", conceptdoi=self.conceptdoi,
                       record_id=dep["id"])
            self.published.append({"id": dep["id"], "version": dep["metadata"]["version"], "doi": dep["doi"]})
            if self.publish_lost:
                return 500, {}, b"{}"
            return ok({"id": dep["id"], "doi": dep["doi"], "conceptdoi": self.conceptdoi}, 202)
        m = re.fullmatch(r"/deposit/depositions/(\d+)/files/(\w+)", path)
        if m and method == "DELETE":
            dep = self.deps[int(m[1])]
            dep["files"] = [f for f in dep["files"] if f["id"] != m[2]]
            return 204, {}, b""
        m = re.fullmatch(r"/deposit/depositions/(\d+)", path)
        if m:
            dep = self.deps.get(int(m[1]))
            if dep is None:
                return 404, {}, b"{}"
            if method == "GET":
                return ok(dep)
            if method == "PUT":
                dep["metadata"] = json.loads(body)["metadata"]
                return ok(dep)
            if method == "DELETE":
                if dep["submitted"]:
                    return 403, {}, b"{}"
                del self.deps[dep["id"]]
                return 201, {}, b""
        m = re.fullmatch(r"/files/b(\d+)/(.+)", path)
        if m and method == "PUT":
            dep = self.deps[int(m[1])]
            md5 = "f" * 32 if self.bad_md5 else hashlib.md5(body).hexdigest()
            dep["files"].append({"id": "new", "filename": m[2], "checksum": "md5:" + md5,
                                 "links": {"self": f"{HOST}/deposit/depositions/{dep['id']}/files/new"}})
            return ok({"key": m[2]}, 201)
        return 404, {}, b'{"message": "no such route"}'

    def paths(self, method):
        return [p for m, p, _ in self.calls if m == method]


@pytest.fixture()
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git = lambda *a: subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@example.org", *a],
                                    check=True, capture_output=True, text=True)
    git("init", "-q")
    (r / ".zenodo.json").write_text(json.dumps({
        "title": "demo", "upload_type": "software", "license": "MIT",
        "creators": [{"name": "Doe, Jane"}], "description": "x",
        "related_identifiers": [{"identifier": "https://example.org/", "relation": "hasPart", "scheme": "url"}]}))
    (r / "README.md").write_text("demo\n")
    git("add", ".")
    git("commit", "-q", "-m", "init")
    git("tag", "v0.3.0")
    git("remote", "add", "origin", "https://x-access-token:abc@github.com/example/aiprov.git")
    return r


def release_json(tmp_path, **over):
    rel = {"tagName": "v0.3.0", "publishedAt": "2026-12-21T06:22:47Z", "isPrerelease": False, "isDraft": False,
           "body": "## 0.3.0\n- first **thing** with `code`\n  continued"}
    rel.update(over)
    p = tmp_path / "release.json"
    p.write_text(json.dumps(rel))
    return p


def run(repo, tmp_path, fake, *flags, env=None, **over):
    args = ["archive", "--repo-dir", str(repo), "--tag", "v0.3.0", "--release-json", str(release_json(tmp_path, **over)),
            *flags]
    return zr.main(args, env={} if env is None else env, transport=fake, sleep=lambda s: None)


def test_new_version_is_published_and_verified(repo, tmp_path, capsys):
    out = tmp_path / "out"
    summary = tmp_path / "summary.md"
    fake = FakeZenodo()
    rc = run(repo, tmp_path, fake, "--yes",
             env={"ZENODO_TOKEN": TOKEN, "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summary)})
    assert rc == 0
    assert fake.paths("POST") == ["/deposit/depositions/102/actions/newversion", "/deposit/depositions/200/actions/publish"]
    dep = fake.deps[200]
    assert dep["metadata"]["version"] == "0.3.0" and dep["metadata"]["publication_date"] == "2026-12-21"
    assert [f["filename"] for f in dep["files"]] == ["aiprov-0.3.0.zip"]  # the inherited file is gone
    assert dep["metadata"]["related_identifiers"][-1]["identifier"] == "https://github.com/example/aiprov/tree/v0.3.0"
    assert "scheme" not in dep["metadata"]["related_identifiers"][0] and dep["metadata"]["license"] == "mit"
    assert "<strong>thing</strong>" in dep["metadata"]["description"]
    assert "doi=10.5281/zenodo.200" in out.read_text() and "status=published" in out.read_text()
    text = summary.read_text()
    assert "10.5281/zenodo.200" in text and re.search(r"\| sha256 \| `[0-9a-f]{64}` \|", text)
    shown = capsys.readouterr()
    assert TOKEN not in shown.out + shown.err and "abc@" not in shown.out  # token and remote credentials stay out


def test_already_published_exits_successfully_without_upload(repo, tmp_path):
    fake = FakeZenodo(versions=(("0.1.0", 101), ("0.2.0", 102), ("0.3.0", 103)))
    out = tmp_path / "out"
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN, "GITHUB_OUTPUT": str(out)}) == 0
    assert not [c for c in fake.calls if c[0] in ("POST", "PUT", "DELETE")]
    assert "status=exists" in out.read_text() and "doi=10.5281/zenodo.103" in out.read_text()


def test_leftover_draft_of_an_earlier_run_is_discarded(repo, tmp_path):
    fake = FakeZenodo(drafts=[{"id": 150, "version": "0.3.0"}])
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN}) == 0
    assert "/deposit/depositions/150" in fake.paths("DELETE")
    assert 150 not in fake.deps and fake.published[-1]["version"] == "0.3.0"


def test_foreign_draft_stops_the_run(repo, tmp_path, capsys):
    fake = FakeZenodo(drafts=[{"id": 150, "version": "9.9.9"}])
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN}) == 1
    assert "did not create" in capsys.readouterr().err
    assert not fake.paths("POST") and not fake.paths("DELETE") and 150 in fake.deps


def test_missing_token_fails_clearly_and_sends_nothing(repo, tmp_path, capsys):
    fake = FakeZenodo()
    assert run(repo, tmp_path, fake, "--yes", env={}) == 1
    assert "ZENODO_TOKEN" in capsys.readouterr().err and fake.calls == []


def test_api_error_during_upload_discards_the_draft(repo, tmp_path, capsys):
    fake = FakeZenodo(fail={("PUT", "/files/b"): 500})
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN}) == 1
    assert "answered 500" in capsys.readouterr().err
    assert not fake.deps and fake.published[-1]["version"] == "0.2.0" and "/actions/publish" not in str(fake.calls)


def test_checksum_mismatch_blocks_publishing(repo, tmp_path, capsys):
    fake = FakeZenodo(bad_md5=True)
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN}) == 1
    assert "checksum" in capsys.readouterr().err
    assert "/actions/publish" not in str(fake.calls) and not fake.deps


def test_wrong_concept_doi_is_reported_after_publishing(repo, tmp_path, capsys):
    fake = FakeZenodo(conceptdoi="10.5281/zenodo.1")
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN}) == 1
    assert "PUBLISHED, BUT VERIFICATION FAILED" in capsys.readouterr().err


def test_lost_publish_answer_is_recovered(repo, tmp_path):
    fake = FakeZenodo(publish_lost=True)
    out = tmp_path / "out"
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN, "GITHUB_OUTPUT": str(out)}) == 0
    assert "doi=10.5281/zenodo.200" in out.read_text()


def test_dry_run_reads_only_and_ignores_the_token(repo, tmp_path, capsys):
    fake = FakeZenodo()
    assert run(repo, tmp_path, fake, env={"ZENODO_TOKEN": TOKEN}) == 0
    assert fake.calls and all(m == "GET" and not auth for m, _, auth in fake.calls)
    text = capsys.readouterr().out
    assert "commit " in text and "aiprov-0.3.0.zip" in text and "version: 0.3.0, publication date: 2026-12-21" in text
    assert "would create a new version of record 102" in text and TOKEN not in text


def test_offline_dry_run_sends_nothing(repo, tmp_path):
    fake = FakeZenodo()
    assert run(repo, tmp_path, fake, "--offline") == 0 and fake.calls == []


@pytest.mark.parametrize("over", [{"isPrerelease": True}, {"isDraft": True, "publishedAt": None}])
def test_prerelease_and_draft_are_skipped(repo, tmp_path, over):
    fake = FakeZenodo()
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN}, **over) == 0 and fake.calls == []


def test_unstable_tag_is_refused(repo, tmp_path, capsys):
    rel = release_json(tmp_path, tagName="v0.4.0-rc.1")
    rc = zr.main(["archive", "--repo-dir", str(repo), "--tag", "v0.4.0-rc.1", "--release-json", str(rel), "--offline"],
                 env={})
    assert rc == 1 and "not a stable release tag" in capsys.readouterr().err


def test_rate_limit_is_retried_and_token_not_sent_to_other_hosts():
    answers = iter([(429, {"Retry-After": "3"}, b""), (200, {}, b'{"ok": true}')])
    waits = []
    client = zr.Client(TOKEN, transport=lambda *a: next(answers), sleep=waits.append)
    assert client.call("GET", "/records/1") == {"ok": True} and waits == [3]
    with pytest.raises(zr.ReleaseError, match="not the Zenodo API"):
        client.call("GET", "https://example.org/steal")


def test_record_doi_is_idempotent():
    import shutil
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for n in ("CITATION.cff", "README.md", "CHANGELOG.md"):
            shutil.copy(ROOT / n, tmp)
        root = pathlib.Path(tmp)
        doi = "10.5281/zenodo.99999999"
        assert zr.record_doi(root, "0.3.0", doi) == ["CITATION.cff", "README.md", "CHANGELOG.md"]
        assert f"value: {doi}\n    description: \"Version 0.3.0\"" in (root / "CITATION.cff").read_text()
        assert f"or a version:\n0.3.0 [{doi}](https://doi.org/{doi}), " in (root / "README.md").read_text()
        assert f"Archived on Zenodo: {doi}" in (root / "CHANGELOG.md").read_text()
        assert zr.record_doi(root, "0.3.0", doi) == []


def test_workflow_is_locked_down():
    text = (ROOT / ".github" / "workflows" / "zenodo.yml").read_text()
    assert not re.search(r"^\s*pull_request(_target)?\s*:", text, re.MULTILINE)
    assert re.search(r"types: \[published\]", text) and "dry_run" in text
    for use in re.findall(r"uses:\s*(\S+)", text):
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", use), f"not pinned by commit SHA: {use}"
    assert text.count("secrets.ZENODO_TOKEN") == 1
    lines, in_run, indent = text.splitlines(), False, 0
    for line in lines:  # no expression is interpolated into a shell script: values travel through env
        if in_run and line.strip() and len(line) - len(line.lstrip()) <= indent:
            in_run = False
        if in_run:
            assert "${{" not in line, line
        m = re.match(r"^(\s*)(- )?run:(.*)$", line)
        if m:
            assert "${{" not in m[3], line
            in_run, indent = m[3].strip() in ("|", ">", "|-"), len(m[1]) + (2 if m[2] else 0)


def _open_pr_script() -> str:
    """The shell of the step 'Open the pull request' of job record-doi, as the runner gets it."""
    lines = (ROOT / ".github" / "workflows" / "zenodo.yml").read_text().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.strip() == "- name: Open the pull request") + 2
    body = []
    for ln in lines[start:]:
        if ln.strip() and len(ln) - len(ln.lstrip()) < 10:
            break
        body.append(ln[10:])
    return "\n".join(body)


def test_record_doi_rerun_after_failed_pr_creation(tmp_path):
    """gh pr create fails (setting off) after the branch was pushed; the rerun commits anew from main and must still push."""
    import shutil
    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    sh = lambda cwd, *a, env=None: subprocess.run(a, cwd=cwd, check=True, capture_output=True, text=True, env=env)
    sh(tmp_path, "git", "init", "-q", "--bare", "-b", "main", str(remote))
    seed.mkdir()
    for n in ("CITATION.cff", "README.md", "CHANGELOG.md"):
        shutil.copy(ROOT / n, seed)
    (seed / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "zenodo_release.py", seed / "scripts")
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
    sh(seed, "git", "init", "-q", "-b", "main")
    sh(seed, "git", "add", ".")
    sh(seed, "git", *ident, "commit", "-q", "-m", "seed")
    sh(seed, "git", "remote", "add", "origin", str(remote))
    sh(seed, "git", "push", "-q", "origin", "main")
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "gh").write_text('#!/bin/sh\n[ "$1 $2" = "pr create" ] && [ -e "$GH_FAIL" ] && exit 1\nexit 0\n')
    (stub / "gh").chmod(0o755)
    script = _open_pr_script()

    def run(n: int, fail: bool):
        work = tmp_path / f"run{n}"
        sh(tmp_path, "git", "clone", "-q", str(remote), str(work))
        fail_flag = tmp_path / "fail"
        fail_flag.write_text("x") if fail else fail_flag.unlink(missing_ok=True)
        env = {"PATH": f"{stub}:{pathlib.Path(shutil.which('python3')).parent}:/usr/bin:/bin", "HOME": str(tmp_path), "VERSION": "0.3.0", "DOI": "10.5281/zenodo.99999999",
               "DEFAULT_BRANCH": "main", "GH_FAIL": str(fail_flag),
               "GIT_AUTHOR_DATE": f"2026-12-25T10:0{n}:00Z", "GIT_COMMITTER_DATE": f"2026-12-25T10:0{n}:00Z"}
        return work, subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script], cwd=work, env=env,
                                    capture_output=True, text=True, check=False)

    _, first = run(1, fail=True)
    assert first.returncode == 1 and "could not be opened" in first.stdout + first.stderr
    work, second = run(2, fail=False)
    assert second.returncode == 0, second.stderr
    head = sh(work, "git", "rev-parse", "HEAD").stdout.strip()
    assert sh(remote, "git", "rev-parse", "chore/zenodo-doi-0.3.0").stdout.strip() == head


def test_published_record_in_the_draft_list_does_not_block(repo, tmp_path, capsys):
    """The real listing of status=draft also returns published records (submitted, state done)."""
    fake = FakeZenodo(drafts=[{"id": 102, "version": "0.2.0", "submitted": True, "state": "done"}])
    out = tmp_path / "out"
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN, "GITHUB_OUTPUT": str(out)}) == 0
    assert "/deposit/depositions/102" not in fake.paths("DELETE")
    assert "doi=10.5281/zenodo.200" in out.read_text()
    assert "skipping deposition 102 (version '0.2.0', state 'done')" in capsys.readouterr().out


def test_open_edit_of_a_published_record_stops_the_run(repo, tmp_path, capsys):
    fake = FakeZenodo(drafts=[{"id": 102, "version": "0.2.0", "submitted": True, "state": "inprogress"}])
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN}) == 1
    err = capsys.readouterr().err
    assert "state='inprogress'" in err and "open edit" in err and "https://zenodo.org/uploads" in err
    assert not [c for c in fake.calls if c[0] in ("POST", "PUT", "DELETE")]


def test_submitted_entry_unknown_to_the_public_listing_stops_the_run(repo, tmp_path, capsys):
    fake = FakeZenodo(drafts=[{"id": 999, "version": "0.2.0", "submitted": True, "state": "done"}])
    assert run(repo, tmp_path, fake, "--yes", env={"ZENODO_TOKEN": TOKEN}) == 1
    assert "did not create" in capsys.readouterr().err
    assert not [c for c in fake.calls if c[0] in ("POST", "PUT", "DELETE")]
