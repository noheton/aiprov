# aiprov

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.23651333.svg)](https://doi.org/10.5281/zenodo.23651333)
[![namespace: w3id.org/aiprov/ns](https://img.shields.io/badge/namespace-w3id.org%2Faiprov%2Fns-007ec6)](https://w3id.org/aiprov/ns)
[![ci](https://github.com/noheton/aiprov/actions/workflows/ci.yml/badge.svg)](https://github.com/noheton/aiprov/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

<img src="assets/aiprov-icon.png" alt="aiprov logo: a white salmon leaping up a waterfall in a teal-to-blue circle" width="120" align="right">

Domain-agnostic **AI provenance over W3C PROV-O**: who (human, AI model, tool) did what to an
artefact, with inference telemetry and a verification ladder whose top rungs only humans may grant.
Works for code, documents, data pipelines, CAD, AAS submodels — any AI-in-the-loop artefact.

**A demo graph, explained:** https://noheton.github.io/aiprov/

Namespace: `https://w3id.org/aiprov/ns#` · Generalised from
[F(AI)²R](https://github.com/noheton/f-ai-r) (arXiv:2607.25637).

## Why provenance?

The infinite-monkey theorem counts only the generating side: given enough random keystrokes, the complete works of
Shakespeare appear. It does not budget for the reader who has to find out whether they did. The April-Fools memo
RFC 2795, "The Infinite Monkey Protocol Suite" ([Christey 2000](https://doi.org/10.17487/rfc2795)), asks this in its
introduction ("how would anybody be able to know?") and answers with a reviewer role that matches transcripts against
a reference annex and a protocol that coordinates many writers. Generative AI has made the writers cheap; the reader
is still a person with a fixed amount of attention.

The anecdote is itself a small provenance case. The line about six apes and the works of Shakespeare is often attached
to the Huxley–Wilberforce debate of 1860; that attribution is disputed, and we have not checked a primary source for it, so
we do not rely on it. Passing a quotation on without its source is the failure aiprov is built to make visible:
a claim without a parent.

aiprov records the reading side. Every non-trivial AI statement is a claim at the rung `unverified`, or at
`ai-confirmed` when an AI checked the source content (the highest rung an AI may grant). Only a registered human can
move a claim to the human rungs (`human-verified`, with `human-read` and `human-confirmed` as aliases and the depth
of the check recorded), and `validate` fails a graph in which an AI did. The graph then states how much of the text
was written by whom, how much was checked by whom, and at what depth, and the counts per rung make the reading effort
visible.

The analogy has a limit. Monkey output is random, so a reader's task is to recognise the rare hit. AI output is not
random: its errors are plausible, which makes skim-reading unreliable. The ladder is therefore not a promise that
everything was read; it tells a reader where targeted, evidenced human review is still missing.

## Install
```bash
uv add "aiprov @ git+https://github.com/noheton/aiprov@v0.2.0"   # or: pip install git+…@v0.2.0
```

## Use
```bash
provlog --base https://your.org/prov/ init
provlog --base https://your.org/prov/ agent --id alice --type human --name "Alice" --orcid 0000-…
provlog --base https://your.org/prov/ agent --id gpt --type ai --model gpt-x --provider Acme
provlog --base https://your.org/prov/ log --activity draft-1 --pass authoring --agent gpt \
        --generated doc.md --used notes.md --input-tokens 1200 --output-tokens 800
provlog --base https://your.org/prov/ claim --id c1 --text "…" --parent draft-1 --agent gpt --state ai-confirmed
provlog --base https://your.org/prov/ validate      # exit 1 on parentless claims or AI-granted human rungs
aiprov-dashboard provenance.ttl -o dashboard.html
```
Two invariants are enforced by `validate`: **no parentless claim**, and **human-only rungs**
(`human-verified`) are never granted by an AI agent. An agent is an AI or a person, never both:
`agent --type human` refuses an id that is an `AIAgent`, and `validate` fails a node typed as both. The check trusts
the registration, so a registered person leaves a trace (`aiprov:registeredBy`); `--record-refusals` also keeps
refused steps, and `provlog refusal` records what a sandbox, an ask rule or a classifier refused
(`tool-permission`, `guardrail`, `classifier`) with the gate, the rule and the reason. A `check` records what a
human was asked about a claim and one section of a source and how they answered (the quote itself is never stored,
only its hash); a promotion to a human-only rung needs every check answered `yes` against a vendored source, and
a graph that sets `--require-checks` demands checks at all.

## Layout
`schema/` vocabulary · `src/aiprov/` CLI · `docs/attributes.md` attribute catalogue ·
`tests/` with a synthetic example graph as fixture.

## Status
0.2.0 (2026-10-25) adds multi-agent orchestration, sharded logging and the human-only check in `claim` and
`source`; 0.1.0 packaged the skill bundle unchanged. The open schema proposals are planned for 0.3.0 (see CHANGELOG).
Releases are archived on Zenodo. Issues and pull requests welcome; the vocabulary is meant to be co-owned by
the systems that depend on it.

## Cite
Archived on Zenodo. Cite all versions with the concept DOI [10.5281/zenodo.23651333](https://doi.org/10.5281/zenodo.23651333), or a version:
0.2.0 [10.5281/zenodo.23651340](https://doi.org/10.5281/zenodo.23651340), 0.1.0 [10.5281/zenodo.23651334](https://doi.org/10.5281/zenodo.23651334). See `CITATION.cff`.

*AI note: repository scaffolded with AI assistance and logged in its own `provenance.ttl`; reviewed by the author.*
