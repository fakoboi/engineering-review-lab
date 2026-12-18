# Engineering Review Lab · Research handoff

This project helps engineering students and researchers trace a review from a search export to individual claims. It runs in one local project with Python 3.12 and uv. Use either Claude Code or Codex. A second model account, hosted database and CAD software are optional.

## What has been built

| Stage | Available in this release |
| --- | --- |
| Start and recover | Start with a title, preserve protocol revisions and resume an existing study. |
| Search and reconcile | Import Web of Science records, preview additional sources and preserve disputed links for human review. |
| Acquire and read | Check permitted open copies, accept manual deposits and cache PDF pages locally. Retrieve relevant passages before opening the original page or figure. |
| Compare | Record units, conditions, source locations and study arms. Keep experiments, published simulations and local modelling separate. |
| Write and audit | Trace claims, preserve draft versions, request an independent source audit and route the referee report to revision or protocol review. Human decisions remain explicit. |

The initial alpha covered imports, review proposals, PDF navigation and manuscript checks. This update connects those steps in a single project. Local trials also explored multiple providers and engineering applications. The portable release has no dependency on those installations. See the [CLI guide](README.md) and [changes](CHANGELOG.md).

## Pilot checkpoint · 18 December 2026

The pilot asks whether adding phase change material to liquid battery cooling changes the hottest cell temperature across the same load interval. Both arms must use comparable module geometry, contact conditions, flow, initial temperature and boundary conditions. A final temperature or a spatial temperature spread cannot stand in for the maximum across cells and time.

| Measure | Count |
| --- | ---: |
| Protocol v2 groups | 1,336 |
| Web of Science groups | 973 |
| Additional groups after reconciliation | 363 |
| Preliminary readings before this batch | 57 |
| New preliminary readings | 59 |
| Total preliminary readings | 116 |
| Remaining for preliminary reading | 1,220 |
| Awaiting retrieval | 1,207 |
| Previously flagged access issues | 13 |
| Final human eligibility decisions under v2 | 0 |

Protocol v2 incorporated traceable searches from OpenAlex, Scopus and IEEE. Four proposed links were approved and one disputed match remained separate. Earlier screening opinions were archived. The group count stays fixed during reading. Update the remaining count from the current local ledger.

The latest batch covered selected sections of 57 HTML articles and two PDFs. The local PDF index contains 57 documents and 1,034 pages across batches. These counts overlap. Preliminary reading means checking relevant full-text sections, tables or figure descriptions. It does not establish final eligibility.

Thirty new readings were reviews. Thirteen involved different designs, four involved air cooling, four focused on fluids, seven covered other cases and one identified a potential direct comparison. That simulation used symmetry. The full module maximum over a common time interval remains unverified. A duplicate DOI in a secondary bibliography was resolved by checking both primary titles. No pooled effect or publication recommendation is available.

## Continue in Claude Code or Codex

1. Open the existing local workspace. Read [AGENTS.md](AGENTS.md) and the [review skill](.claude/skills/engineering-review/SKILL.md). Follow the user's language preference.
2. Look for the study's private `RESUME.md`, `reading-list.csv` and `full-check/reading-v2/` folder. Compare `receipt.json`, `readings.csv` and `remaining.csv` with the current ledger. Treat this dated report as a checkpoint.
3. If you only have the public clone, the private review is absent. Open the authorized original workspace to resume it. Use the [README](README.md) for a new review or synthetic demonstration. Do not create an empty replacement study.
4. In the original workspace run `uv run --locked python review.py resume STUDY_ID --workers 2` with the actual folder name. Check incoming files and ambiguous matches. Use the separate HTML reading ledger as well as the PDF index.
5. Prioritize the first four primary sources in the remaining list. Check permitted copies and move to the next accessible source if blocked. Of the pending groups, 52 lacked a usable DOI link and 38 had additional locations to check. An address alone does not establish permission. Do not exclude papers by abstract or priority score.
6. Check identity, full methods, comparator, figure axes, units and timing. Record source locations and unresolved points. Reconcile counts after each batch. Keep one writer for the ledger. Never infer human approval.
7. The working draft covers the introduction and methods. Hold the results until matched evidence is verified. If no eligible pair is found, pause drafting and discuss the protocol with the researcher. Complete source review and independent scientific review before selecting a journal.

The public repository contains code, synthetic examples and this aggregate report. Original exports, licensed texts, private ledgers, correspondence and draft manuscripts remain local. Software checks do not validate scientific claims. Live Claude Code execution and institutional access must be checked in the user's own environment.
