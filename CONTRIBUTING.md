# Contributing

We welcome examples from every engineering discipline. Start with a small synthetic case that demonstrates a specific research or software problem.

1. Fork the project and create a branch. Use Python 3.12 and run `uv sync --locked`.
2. Add a passing case and a case that must be held for review. For a bug, reproduce the failure first. Keep existing regression tests and update the sorted test inventory in `docs/regression-tests.txt` when adding tests.
3. Run `uv run --locked python verify.py`. Include your operating system, command and outcome in the pull request.
4. Inspect your diff. Keep study files, personal data, licensed exports, PDFs, model transcripts and secrets out of patches, issue reports and CI logs.

Explain any change to eligibility rules or the human approval process. Leave release checksums to the maintainer. Submit only material you have permission to share under the project license. Follow the [security policy](SECURITY.md) for sensitive reports.
