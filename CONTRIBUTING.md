# Contributing to WarpBeam

Thank you for your interest in contributing to WarpBeam.

## Design principles

Before opening a pull request, keep these core invariants in mind:

- **Zero third-party runtime dependencies** for the core text workflow (Python 3.11+ stdlib and SQLite FTS5 only).
- **Evidence only, never answer generation** inside WarpBeam.
- **Fail-closed provenance:** stale, withdrawn, or tampered references must never silently drift or leak replacement text.
- **Contract stability:** `tests/contracts/agent-v1.json` is frozen. Do not regenerate it to make failing tests pass. Breaking contract changes require a new schema/route version and an explicit migration path.
- **Reproducible, clean fixtures:** never commit private corpora, personal file paths, credentials, or copyrighted third-party papers. Use synthetic fixtures or explicitly open-licensed data.

## Local verification

A good first contribution is a minimal counterexample. Try
`python3 examples/impact.py --check-page` and describe a source change that
should affect a different set of claims. For a bug report use only synthetic
examples and follow the [security policy](SECURITY.md) for private reports.

Run the source test suite:

```sh
./scripts/check.sh
```

Run the full offline package build, archive audit, clean-venv installation, and CLI/HTTP replay:

```sh
python -m pip install --require-hashes -r ci.lock
python scripts/verify_dist.py
```

If you touch PDF extraction, also run with the pinned optional dependency (`pypdf==7.0.1`):

```sh
python scripts/verify_dist.py --pdf-wheel /path/to/pypdf-7.0.1-py3-none-any.whl
```

## Pull request checklist

1. Include focused unit or integration tests covering both the happy path and failure/counterexample cases.
2. Confirm `./scripts/check.sh` and `scripts/verify_dist.py` pass without external network access.
3. Update relevant documentation in `docs/` if behavior, CLI flags, or limits change.
4. Keep commits scoped and descriptive.

## Licensing

By submitting a contribution, you agree that your work will be licensed under the repository's [Apache-2.0](LICENSE) license.
