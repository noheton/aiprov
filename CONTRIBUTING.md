# Contributing

aiprov is meant to be co-owned by the systems that depend on it. Issues and pull requests are
welcome; schema changes follow one rule: **extend, don't fork** — additive changes land in a minor
release, anything that changes the meaning of an existing term gets a deprecation first and a
migration script.

- Discuss schema changes in an issue before a PR.
- Every schema change, additive ones too, adds one migration step to `MIGRATION_STEPS` in `provlog.py` (it may be a no-op) and, at each release, the fixture graph of the previous version in `tests/fixtures/versions/`. `tests/test_migrate.py` migrates every fixture there and validates the result.
- Every PR runs the tests; a schema change adds or updates a fixture.
- The repository logs its own AI-assisted work in `provenance.ttl` (`provlog log …`); please do the
  same for AI-assisted contributions, and never grant `human-verified` from an AI agent.
- By contributing you agree to the MIT licence.

AI agents and humans working with AI follow `AGENTS.md`: the session is logged in `provenance.ttl`, and CI validates the
graph (job `provenance`; the test `tests/test_repository_provenance.py` does the same locally).

## Releasing
1. Cut the release as before (version in `pyproject.toml`, `CITATION.cff`, `codemeta.json`; CHANGELOG section; tag `vX.Y.Z`; GitHub release).
2. Publishing the GitHub release starts the workflow `zenodo` (`.github/workflows/zenodo.yml`, `scripts/zenodo_release.py`): it archives the tag on Zenodo as a new version of the concept record 10.5281/zenodo.23651333 and writes version DOI and sha256 to the job summary. Prereleases and drafts are skipped; a version that is already there is a success without upload. It needs the repository secret `ZENODO_TOKEN` (Zenodo personal access token, scopes `deposit:write` and `deposit:actions`).
3. The workflow then opens a pull request `chore/zenodo-doi-X.Y.Z` that records the version DOI in `CITATION.cff`, `README.md` and `CHANGELOG.md` (needs Settings > Actions > General > "Allow GitHub Actions to create and approve pull requests"). Review and merge it; the workflow never pushes to `main`. Per the GitHub docs, a pull request opened with `GITHUB_TOKEN` does not start the CI workflows by itself: the `pull_request` runs are created in an approval-required state. The simplest way to get CI on it is the button "Approve workflows to run" in the merge box (a user with write access); a GitHub App token or personal access token for `gh pr create` would avoid the click but needs another secret.
4. For an existing tag (or after a failed run): Actions > zenodo > Run workflow with `tag` and `dry_run`. The dry run (default) reads Zenodo anonymously and uploads nothing; run it again with `dry_run` off to publish. A published DOI cannot be withdrawn.
