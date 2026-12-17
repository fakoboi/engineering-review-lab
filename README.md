# Engineering Review Lab

[![Portable checks](https://github.com/fakoboi/engineering-review-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/fakoboi/engineering-review-lab/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-18795f)](LICENSE)

**Free and open source · Python 3.12 · Windows and Linux · Alpha**

A local Python toolkit for engineering literature reviews. Preserve the path from an authorized Web of Science export to study selection, measurements, source checks and a versioned manuscript. The tools use local files. An optional agent workflow can prepare independent proposals for human review.

Use the toolkit to ask a practical question about two reported measurements. Did the authors change only the intervention, or did they also change the test conditions?

```mermaid
flowchart LR
    A[Authorized export] --> B[Reconcile records]
    B --> C[Screening proposals]
    C --> D{Human review}
    D -->|Include| E[Locate evidence]
    D -->|Unresolved| F[Pending]
    E --> G[Compare conditions]
    G --> H[Audit draft claims]
    H --> I[Human approval]
```

**Alpha scope** — The included examples use synthetic records. End-to-end scientific validation is ongoing. Keep backups of your work. A passing check cannot establish that a source is accurate or that a review is complete.

## Five-minute offline demo

Download and unpack the [alpha release](https://github.com/fakoboi/engineering-review-lab/releases/tag/v0.1.0-alpha), or clone the repository with Git.

~~~sh
git clone https://github.com/fakoboi/engineering-review-lab.git
cd engineering-review-lab
~~~

Install Python 3.12 and [uv](https://docs.astral.sh/uv/). Run these commands in the repository root. The first sync needs network access to PyPI. No provider key is required for the checks.

~~~sh
uv sync --locked --python 3.12
uv run --locked python verify.py
uv run --locked python demo.py
uv run --locked python matched.py examples/pair.json
uv run --locked python pdf_trial.py
~~~

The synthetic demo prints a new folder under `studies/`. Expect 16 records, 14 measurement candidates and two context mismatches. Compare the two latency rows in `measurements.csv` and `generated/normalized.csv`. The deliberately different conditions block that comparison. The demo contains simulated human decisions. Never copy them to a real study.

The synthetic pair checks a single intervention. Here is the output from `matched.py examples/pair.json`.

~~~json
{
  "synthetic_insulation": {
    "status": "candidate",
    "reasons": []
  }
}
~~~

Change one arm's geometry in a private copy and run the same command on that copy. Expect a nonzero exit and `mismatch:geometry`. Supply every relevant setting, with matching names, units and precision. Each observation records the intervention's direction relative to baseline. Conflicting directions, missing data and different settings hold the pair. The tool cannot verify the underlying source or detect an omitted covariate. If present, `matched.json` in a study folder is checked at delivery.

## Start a real review

1. Run `uv run --locked python review.py init study01`. Replace the headings in `studies/study01/protocol.md` with your question, criteria, planned search and synthesis. Some templates and role prompts default to Turkish. Adapt them to your review language. After human approval, inspect `prisma.py study01 register --help` for versioned registration options.
2. Place authorized tagged plain-text exports in `studies/study01/raw/`. Fill in `searches.csv` with date, database, indexes, exact query, filters, total hits, file name and inclusive range. Use `none` for no filters. Keep originals unchanged. Run `uv run --locked python review.py import study01`. Inspect the manifest, UT duplicates and possible pairs under `generated/`. Investigate reports sharing a study population. Never edit generated files as a substitute for decisions.
3. Record human decisions separately at screening and full-text stages. Record precise locators and limitations for every finding. Keep missing sources pending. Use markers such as `[[E1]]` in draft.md. Store allowed excerpts and source reviews locally. Only a person reviewing the source may approve evidence or support.
4. Use `review.py normalize study01` for measurement conversions and `review.py check study01` for an interim audit. Run all scripts with `uv run --locked python`. The PDF example tests a generated document. Verify labels, uncertainty and axes manually. Real PDF benchmarks and article files are excluded.
5. Inspect `manuscript.py study01 --help` for revision, audit packet and export commands. For delivery run `uv run --locked python verify.py --study study01`. Inspect `.checks/latest.json`. A pass checks recorded links and workflow invariants. Independent scientific review is still required.

## Codex and Claude Code

Both clients can use the same CLI. Role definitions are under `.codex/agents` and `.claude/agents`. A planner drafts the search. Two isolated screeners suggest decisions. An extractor records candidate evidence. A separate auditor checks each claim. A mapper can summarize permitted metadata. The coordinator keeps final decisions with a human.

Try `uv run --locked python platforms_cli.py render codex examples/task.json` and substitute `claude` for the second client. Rendering prints a prompt locally. For two independent proposals, use `workflow.py study01 start`, then `tasks A` and `tasks B` on the same project, keeping responses separate. Submit each JSON response with `workflow.py study01 submit A response.json` or the corresponding B command. Store response files under the ignored study folder. Inspect `status` before making a human decision. Two model outputs do not count as two human reviewers.

## Reducing model usage

Run `uv run --locked python workflow.py study01 plan --limit 10` to see pending counts and estimated sessions per reviewer locally. For permitted records, use `tasks A --balanced --limit 10` and `tasks B --balanced --limit 10` separately. The coordinator's `next --ready-only` defers extraction and audit requests until approved source excerpts exist. Use `pdf_evidence.py study01 paper.pdf --find "control" "temperature"` to locate pages locally before reading them. A missing match never establishes absence.

Optional `screening_trial.py standard` and `screening_trial.py lean` use the installed Codex CLI with ten synthetic cases. Lean disables apps, plugins and web search for the isolated invocation. Compare input, cached input, output and classification errors in the generated trial files. Token counts are not billing estimates. The local comparison requires the separate Claude CLI, llama.cpp and a compatible Qwen model. The trial never selects a reviewer or approves a record.

## Privacy and maintenance

Keep research data, reports, credentials and responses out of Git. Review new files before staging. Never give an agent unrestricted access to a private project. The optional online integrity check sends DOIs to Crossref and OpenAlex. Live synthetic trials use separately installed model clients and can incur charges. The offline test suite calls neither. Agent logs, private history, institution-specific instructions and external source fixtures are excluded from this distribution.

CI runs the portable test inventory, license checks and synthetic demo on Windows and Linux. Repository history checks and source-specific audits belong to the development repository. Review `SHA256SUMS` against a trusted checkout when distributing a snapshot. It records the initial files and must be regenerated for a new release.

The original software is [MIT licensed](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md). Database rights, articles, models and external services have their own terms.

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Release notes](CHANGELOG.md)
