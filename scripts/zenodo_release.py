#!/usr/bin/env python3
"""zenodo_release.py - archive a tagged release on Zenodo as a new version of the aiprov concept record.

  python3 scripts/zenodo_release.py archive --tag v0.3.0 --release-json release.json [--yes] [--offline]
  python3 scripts/zenodo_release.py record-doi --version 0.3.0 --doi 10.5281/zenodo.<id>

`archive` is a dry run unless --yes is given: it builds the file (`git archive` of the tag), shows the metadata and,
unless --offline, asks Zenodo (anonymously, read-only) whether the version is already there. With --yes it publishes.
A published DOI cannot be withdrawn, so --yes is passed only by the release workflow (.github/workflows/zenodo.yml).

The token is read from the environment variable ZENODO_TOKEN (repository secret; scopes deposit:write and
deposit:actions) and is never printed. The release data comes from `gh release view <tag> --json
tagName,publishedAt,isPrerelease,isDraft,body`. Metadata: .zenodo.json of the tag, plus version, publication date (the
day the release was published), the release notes as description and the tag as `isSupplementTo`.

Steps of `archive --yes` (stop at the first failure):
  1. a prerelease or draft is skipped; the version already under the concept is a success without any upload;
  2. a leftover unpublished draft of the concept is discarded if it is ours (unsubmitted, version = this one or the
     latest published one); any other draft stops the run (somebody is editing);
  3. new version of the latest record, metadata, file, read back and compared (md5) before publishing;
  4. publish, then check concept DOI, state, version and file checksum of the published deposition.

`record-doi` writes the version DOI into CITATION.cff, README.md and CHANGELOG.md (idempotent); the workflow
puts that into a pull request, never directly onto main.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

HOST = "https://zenodo.org/api"
CONCEPT_RECID = "23651333"
CONCEPT_DOI = "10.5281/zenodo.23651333"
USER_AGENT = "aiprov-release/1.0 (+https://github.com/noheton/aiprov)"
KEEP = ("upload_type", "title", "creators", "contributors", "keywords", "notes", "language", "communities", "grants")
TAG_RE = re.compile(r"v(\d+\.\d+\.\d+)")
DOI_RE = re.compile(r"10\.5281/zenodo\.\d+")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class ReleaseError(Exception):
    """A failure that ends the run with a clear message."""


# ---------------------------------------------------------------- HTTP

class _Redirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects (the concept id redirects to the latest record) but never carry the token to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            for store in (new.headers, new.unredirected_hdrs):
                store.pop("Authorization", None)
        return new


def urlopen_transport(method: str, url: str, headers: dict, body: bytes | None):
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.build_opener(_Redirect).open(req, timeout=300) as f:
            return f.status, dict(f.headers), f.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ReleaseError(f"{method} {url.replace(HOST, '')}: network error: {e}") from e


class Client:
    def __init__(self, token: str | None = None, transport=urlopen_transport, sleep=time.sleep):
        self.token, self.transport, self.sleep = token, transport, sleep

    def call(self, method: str, url: str, data: dict | None = None, raw: bytes | None = None):
        url = url if url.startswith("http") else HOST + url
        if not url.startswith(HOST + "/"):
            raise ReleaseError(f"refusing to call {url.split('?')[0]}: not the Zenodo API")
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        body = None
        if raw is not None:
            body, headers["Content-Type"] = raw, "application/octet-stream"
        elif data is not None:
            body, headers["Content-Type"] = json.dumps(data).encode(), "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        path = url.replace(HOST, "").split("?")[0]
        for attempt in range(4):
            status, resp_headers, text = self.transport(method, url, headers, body)
            if status == 429 and attempt < 3:
                wait = str({k.lower(): v for k, v in resp_headers.items()}.get("retry-after", "5"))
                self.sleep(min(int(wait) if wait.isdigit() else 5, 120))
                continue
            break
        if status >= 400:
            raise ReleaseError(f"{method} {path} answered {status}: {text.decode('utf-8', 'replace')[:400]}")
        return json.loads(text) if text.strip() else None


# ---------------------------------------------------------------- metadata

def inline(text: str) -> str:
    """Code spans stay literal; outside them bold, Markdown links and bare URLs become HTML."""
    out = []
    for part in re.split(r"(`[^`]+`)", text):
        if len(part) > 1 and part.startswith("`") and part.endswith("`"):
            out.append(f"<code>{html.escape(part[1:-1], quote=False)}</code>")
            continue
        s = html.escape(part, quote=False)
        s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', s)
        out.append(re.sub(r'(?<!href=")(?<!">)(https?://[^\s<)]+[^\s<).,;:])', r'<a href="\1">\1</a>', s))
    return "".join(out)


def md_to_html(text: str) -> str:
    """The Markdown subset release notes use: paragraphs, `- ` lists with indented continuations, headings."""
    blocks: list[str] = []
    para: list[str] = []
    items: list[str] = []

    def flush() -> None:
        if para:
            blocks.append(f"<p>{inline(' '.join(para))}</p>")
            para.clear()
        if items:
            blocks.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>")
            items.clear()

    for line in text.splitlines():
        s = line.strip()
        if not s or set(s) == {"-"}:
            flush()
        elif s.startswith("#"):
            flush()
            blocks.append(f"<h3>{inline(s.lstrip('#').strip())}</h3>")
        elif s.startswith("- "):
            if para:
                flush()
            items.append(s[2:])
        elif items and line.startswith((" ", "\t")):
            items[-1] += " " + s
        else:
            if items:
                flush()
            para.append(s)
    flush()
    return "".join(blocks)


def build_metadata(zenodo: dict, version: str, date: str, notes_html: str, repo_url: str, tag: str) -> dict:
    md = {k: zenodo[k] for k in KEEP if zenodo.get(k)}
    md.update(version=version, publication_date=date, access_right="open", description=notes_html,
              license=str(zenodo.get("license", "")).lower())
    related = [{k: v for k, v in r.items() if k != "scheme"} for r in zenodo.get("related_identifiers", [])]
    related.append({"identifier": f"{repo_url}/tree/{tag}", "relation": "isSupplementTo", "resource_type": "software"})
    md["related_identifiers"] = related
    missing = [k for k in ("title", "creators", "description", "license", "upload_type") if not md.get(k)]
    if missing:
        raise ReleaseError(f"metadata lacks {', '.join(missing)}")
    return md


# ---------------------------------------------------------------- git and release data

def git(repo: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if done.returncode:
        raise ReleaseError(f"git {' '.join(args[:2])} failed: {done.stderr.strip()[:300]}")
    return done.stdout.strip()


def repo_url_of(repo: pathlib.Path) -> str:
    remote = git(repo, "remote", "get-url", "origin")
    remote = re.sub(r"^(https?://)[^@/]+@", r"\1", remote)  # never keep credentials of a remote URL
    return re.sub(r"\.git$", "", re.sub(r"^git@github\.com:", "https://github.com/", remote)).rstrip("/")


def load_release(path: pathlib.Path, tag: str) -> dict:
    try:
        rel = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ReleaseError(f"cannot read release data {path}: {e}") from e
    if rel.get("tagName") != tag:
        raise ReleaseError(f"release data is for {rel.get('tagName')!r}, not {tag!r}")
    if not DATE_RE.fullmatch(str(rel.get("publishedAt", ""))[:10]) and not (rel.get("isDraft") or rel.get("isPrerelease")):
        raise ReleaseError("release data has no publishedAt date")
    return rel


def make_archive(repo: pathlib.Path, tag: str, name: str, version: str, out_dir: pathlib.Path) -> pathlib.Path:
    path = out_dir / f"{name}-{version}.zip"
    git(repo, "archive", "--format=zip", f"--prefix={name}-{version}/", "-o", str(path), f"refs/tags/{tag}")
    return path


# ---------------------------------------------------------------- Zenodo flow

def norm_md5(value: str | None) -> str:
    return str(value or "").removeprefix("md5:").lower()


def published_versions(client: Client, concept: str) -> tuple[int, list[dict]]:
    """(id of the latest published record, every published version of the concept)."""
    latest = client.call("GET", f"/records/{concept}")  # the concept id redirects to the latest version
    if str(latest.get("conceptrecid")) != concept:
        raise ReleaseError(f"record {concept} belongs to concept {latest.get('conceptrecid')}, expected {concept}")
    size, page, found = (100 if client.token else 25), 1, []
    while True:
        res = client.call("GET", f"/records/{latest['id']}/versions?size={size}&page={page}")
        hits = res["hits"]["hits"]
        found += [{"id": h["id"], "version": h.get("metadata", {}).get("version"), "doi": h.get("doi"),
                   "md5": [norm_md5(f.get("checksum")) for f in h.get("files", [])]} for h in hits]
        if len(hits) < size or len(found) >= res["hits"].get("total", 0):
            return latest["id"], found
        page += 1


def concept_drafts(client: Client, concept: str) -> list[dict]:
    out, page = [], 1
    while True:
        res = client.call("GET", f"/deposit/depositions?status=draft&all_versions=true&size=100&page={page}")
        out += [d for d in res if str(d.get("conceptrecid")) == concept]
        if len(res) < 100:
            return out
        page += 1


def discard(client: Client, draft_id, log) -> None:
    try:
        client.call("DELETE", f"/deposit/depositions/{draft_id}")
        log(f"discarded unpublished draft {draft_id}")
    except ReleaseError as e:  # best effort: the next run sees the draft again and handles it
        log(f"warning: could not discard draft {draft_id}: {e}")


def publish_new_version(client: Client, *, concept: str, concept_doi: str, latest_id: int, latest_version: str,
                        md: dict, file: pathlib.Path, md5: str, log, versions: list[dict]) -> dict:
    version = md["version"]
    published_ids = {v["id"] for v in versions}
    for d in concept_drafts(client, concept):
        dv = (d.get("metadata") or {}).get("version")
        state = d.get("state")
        if d.get("submitted") and state == "done" and d.get("id") in published_ids:
            # the deposition listing also returns published records; they are not drafts and are never touched
            log(f"skipping deposition {d.get('id')} (version {dv!r}, state {state!r}): a published record, no open edit")
            continue
        if d.get("submitted") or dv not in {version, latest_version}:
            hint = ""
            if d.get("submitted") and state == "inprogress":
                hint = ("; the published record has an open edit, publish or discard it at "
                        "https://zenodo.org/uploads")
            raise ReleaseError(
                f"deposition {d.get('id')} of this concept is an unpublished or edited draft (version {dv!r}, "
                f"state={state!r}, submitted={d.get('submitted')}) that this workflow did not create{hint}; "
                "finish or delete it at https://zenodo.org/uploads, then run again")
        log(f"leftover draft {d['id']} (version {dv!r}) of an earlier run")
        client.call("DELETE", f"/deposit/depositions/{d['id']}")
    try:
        parent = client.call("POST", f"/deposit/depositions/{latest_id}/actions/newversion")
    except ReleaseError as e:
        raise ReleaseError(f"{e}; a draft of this concept may exist, see https://zenodo.org/uploads") from e
    draft = client.call("GET", parent["links"]["latest_draft"])
    draft_id = draft["id"]
    try:
        if str(draft.get("conceptrecid")) != concept:
            raise ReleaseError(f"new version belongs to concept {draft.get('conceptrecid')}, expected {concept}")
        client.call("PUT", f"/deposit/depositions/{draft_id}", data={"metadata": md})
        for f in draft.get("files", []):
            client.call("DELETE", f["links"]["self"])
        client.call("PUT", f"{draft['links']['bucket']}/{file.name}", raw=file.read_bytes())
        check = client.call("GET", f"/deposit/depositions/{draft_id}")
        names = [f.get("filename") for f in check.get("files", [])]
        if names != [file.name]:
            raise ReleaseError(f"draft {draft_id} holds files {names}, expected only {file.name}")
        if norm_md5(check["files"][0].get("checksum")) != md5:
            raise ReleaseError("checksum of the uploaded file differs from the local file (md5)")
        if (check.get("metadata") or {}).get("version") != version:
            raise ReleaseError(f"draft {draft_id} has version {(check.get('metadata') or {}).get('version')!r}")
    except Exception:
        discard(client, draft_id, log)
        raise
    log(f"draft {draft_id} checked (concept, version, file md5 {md5}); publishing")
    try:
        rec = client.call("POST", f"/deposit/depositions/{draft_id}/actions/publish")
    except ReleaseError as e:
        # the answer may have been lost although Zenodo published: look before giving up
        _, versions = published_versions(client, concept)
        done = next((v for v in versions if v["version"] == version), None)
        if not done:
            raise ReleaseError(f"{e}; the draft {draft_id} is left, the next run discards and redoes it") from e
        log("publish answered an error but the version is published; verifying")
        rec = {"id": done["id"], "doi": done["doi"]}
    dep = client.call("GET", f"/deposit/depositions/{draft_id}")
    doi = rec.get("doi") or dep.get("doi") or ""
    problems = []
    if (rec.get("conceptdoi") or dep.get("conceptdoi")) != concept_doi:
        problems.append(f"concept DOI is {rec.get('conceptdoi') or dep.get('conceptdoi')!r}, expected {concept_doi}")
    if not DOI_RE.fullmatch(doi) or doi == concept_doi:
        problems.append(f"version DOI {doi!r} is not a version DOI")
    if dep.get("state") != "done" or not dep.get("submitted"):
        problems.append(f"deposition state {dep.get('state')!r}, submitted={dep.get('submitted')}")
    if (dep.get("metadata") or {}).get("version") != version:
        problems.append("published version differs")
    if [norm_md5(f.get("checksum")) for f in dep.get("files", [])] != [md5]:
        problems.append("file checksum (md5) of the published deposition differs")
    if problems:
        raise ReleaseError(f"PUBLISHED, BUT VERIFICATION FAILED (DOI {doi}, deposition {draft_id}; a published DOI "
                           f"cannot be withdrawn, check it by hand): " + "; ".join(problems))
    return {"status": "published", "doi": doi, "conceptdoi": concept_doi, "record_id": dep.get("record_id") or draft_id}


# ---------------------------------------------------------------- outputs

def write_outputs(result: dict, env) -> None:
    doi = result.get("doi", "")
    if doi and not DOI_RE.fullmatch(doi):
        doi = ""
    if env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"status={result['status']}\nversion={result.get('version', '')}\ndoi={doi}\n")
    if env.get("GITHUB_STEP_SUMMARY"):
        rows = [("status", result["status"]), ("tag", result.get("tag")), ("version", result.get("version")),
                ("commit", result.get("commit")), ("file", result.get("file")), ("sha256", result.get("sha256")),
                ("md5", result.get("md5")), ("version DOI", doi or "-"), ("concept DOI", result.get("conceptdoi"))]
        text = "### Zenodo archive\n\n| | |\n|---|---|\n" + "".join(f"| {k} | `{v}` |\n" for k, v in rows if v)
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text + "\n")


# ---------------------------------------------------------------- commands

def cmd_archive(a, env, transport, sleep) -> int:
    log = lambda msg: print(msg, flush=True)
    token = (env.get("ZENODO_TOKEN") or "").strip()
    if a.yes and not token:
        raise ReleaseError("ZENODO_TOKEN is not set (repository secret ZENODO_TOKEN of noheton/aiprov: a Zenodo "
                           "personal access token with the scopes deposit:write and deposit:actions)")
    m = TAG_RE.fullmatch(a.tag)
    if not m:
        raise ReleaseError(f"tag {a.tag!r} is not a stable release tag (vMAJOR.MINOR.PATCH)")
    version = m.group(1)
    repo = a.repo_dir.resolve()
    rel = load_release(a.release_json, a.tag)
    if rel.get("isPrerelease") or rel.get("isDraft"):
        log(f"skipped: release {a.tag} is a {'draft' if rel.get('isDraft') else 'prerelease'}; only published releases are archived")
        write_outputs({"status": "skipped", "tag": a.tag, "version": version}, env)
        return 0
    date = str(rel["publishedAt"])[:10]
    commit = git(repo, "rev-parse", f"refs/tags/{a.tag}^{{commit}}")
    zenodo = json.loads(git(repo, "show", f"refs/tags/{a.tag}:.zenodo.json"))
    repo_url = repo_url_of(repo)
    name = repo_url.rsplit("/", 1)[-1]
    md = build_metadata(zenodo, version, date, md_to_html(rel.get("body") or ""), repo_url, a.tag)

    with tempfile.TemporaryDirectory() as tmp:
        file = make_archive(repo, a.tag, name, version, pathlib.Path(tmp))
        blob = file.read_bytes()
        sha256, md5 = hashlib.sha256(blob).hexdigest(), hashlib.md5(blob).hexdigest()  # Zenodo reports md5
        result = {"status": "dry-run", "tag": a.tag, "version": version, "commit": commit[:12], "file": file.name,
                  "sha256": sha256, "md5": md5, "conceptdoi": a.concept_doi}
        log(f"{'publishing' if a.yes else 'would publish'} {name} {a.tag} (commit {commit[:12]}) on Zenodo as a new "
            f"version of concept {a.concept_recid}")
        log(f"file: {file.name}, {len(blob)} bytes, sha256 {sha256}, md5 {md5}")
        log(f"version: {version}, publication date: {date}")
        log("metadata: " + json.dumps(md, indent=1, ensure_ascii=False))
        if a.offline and not a.yes:
            log("dry run (offline): nothing was sent")
            write_outputs(result, env)
            return 0
        client = Client(token if a.yes else None, transport, sleep)  # a dry run never uses the token
        latest_id, versions = published_versions(client, a.concept_recid)
        existing = next((v for v in versions if v["version"] == version), None)
        if existing:
            log(f"Zenodo already holds version {version} under concept {a.concept_recid}: DOI {existing['doi']} "
                f"(record {existing['id']}); nothing to upload")
            result.update(status="exists", doi=existing["doi"])
        elif not a.yes:
            log(f"version {version} is not yet under concept {a.concept_recid}; would create a new version of record "
                f"{latest_id}")
            log("dry run: nothing was sent (read-only requests only; --yes publishes)")
        else:
            latest_version = next((v["version"] for v in versions if v["id"] == latest_id), None)
            result.update(publish_new_version(client, concept=a.concept_recid, concept_doi=a.concept_doi,
                                              latest_id=latest_id, latest_version=latest_version, md=md, file=file,
                                              md5=md5, log=log, versions=versions))
            log(f"published {a.tag}: DOI {result['doi']}, concept DOI {result['conceptdoi']}, sha256 {sha256}")
    write_outputs(result, env)
    return 0


def _edit(path: pathlib.Path, change) -> bool:
    old = path.read_text(encoding="utf-8")
    new = change(old)
    if new != old:
        path.write_text(new, encoding="utf-8")
    return new != old


def record_doi(root: pathlib.Path, version: str, doi: str, concept_doi: str = CONCEPT_DOI) -> list[str]:
    """Write the version DOI into CITATION.cff, README.md and CHANGELOG.md; returns the files changed."""
    link = f"[{doi}](https://doi.org/{doi})"

    def cff(t: str) -> str:
        if f"value: {doi}\n" in t:
            return t
        anchor = re.compile(r'(    description: "All versions \(concept DOI\)"\n)')
        if not anchor.search(t):
            raise ReleaseError("CITATION.cff: the concept DOI identifier entry was not found")
        return anchor.sub(lambda m: m.group(1) + f'  - type: doi\n    value: {doi}\n    description: "Version {version}"\n', t, 1)

    def readme(t: str) -> str:
        if f"[{doi}]" in t:
            return t
        if "or a version:\n" not in t:
            raise ReleaseError("README.md: the line 'or a version:' of the Cite section was not found")
        return t.replace("or a version:\n", f"or a version:\n{version} {link}, ", 1)

    def changelog(t: str) -> str:
        if f"Archived on Zenodo: {doi}" in t:
            return t
        head = re.compile(rf"^(## {re.escape(version)}\b.*\n)", re.MULTILINE)
        if not head.search(t):
            raise ReleaseError(f"CHANGELOG.md: no section for {version}")
        return head.sub(lambda m: m.group(1) + f"Archived on Zenodo: {doi} (concept {concept_doi}).\n", t, 1)

    changed = []
    for name, fn in (("CITATION.cff", cff), ("README.md", readme), ("CHANGELOG.md", changelog)):
        if _edit(root / name, fn):
            changed.append(name)
    return changed


def cmd_record_doi(a) -> int:
    if not re.fullmatch(r"\d+\.\d+\.\d+", a.version) or not DOI_RE.fullmatch(a.doi):
        raise ReleaseError("--version must be MAJOR.MINOR.PATCH and --doi a Zenodo DOI (10.5281/zenodo.<id>)")
    changed = record_doi(a.root.resolve(), a.version, a.doi)
    print("changed: " + ", ".join(changed) if changed else "nothing to change: the version DOI is already recorded")
    return 0


def main(argv: list[str] | None = None, env=None, transport=urlopen_transport, sleep=time.sleep) -> int:
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("archive", help="archive a release on Zenodo (dry run without --yes)")
    p.add_argument("--repo-dir", type=pathlib.Path, default=pathlib.Path("."))
    p.add_argument("--tag", required=True)
    p.add_argument("--release-json", required=True, type=pathlib.Path)
    p.add_argument("--concept-recid", default=CONCEPT_RECID)
    p.add_argument("--concept-doi", default=CONCEPT_DOI)
    p.add_argument("--offline", action="store_true", help="dry run without any request")
    p.add_argument("--yes", action="store_true", help="publish (needs ZENODO_TOKEN)")
    r = sub.add_parser("record-doi", help="write the version DOI into CITATION.cff, README.md, CHANGELOG.md")
    r.add_argument("--root", type=pathlib.Path, default=pathlib.Path("."))
    r.add_argument("--version", required=True)
    r.add_argument("--doi", required=True)
    a = ap.parse_args(argv)
    try:
        return cmd_record_doi(a) if a.cmd == "record-doi" else cmd_archive(a, env, transport, sleep)
    except ReleaseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
