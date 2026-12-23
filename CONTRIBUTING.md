# Contributing

Thank you for your interest in improving **Edwards Technology & Operations**.

Note that this repository is published under a proprietary all-rights-reserved license (see [LICENSE](LICENSE)). Before submitting external contributions or redistributing code, review the licensing terms.

## Development Setup

Create an isolated virtual environment and install runtime plus development/audit dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt pytest httpx2 ruff bandit pip-audit
```

Copy `.env.example` to `.env` for local testing if needed (never commit `.env` or `.db` files):

```bash
cp .env.example .env
```

## Verification Checks

Run all automated checks locally before opening a pull request:

```bash
ruff check app tests
bandit -r app
pip-audit -r requirements.txt
pytest -v tests
docker compose config --quiet
docker build -t local-ci-test .
```

## Guidelines

- Keep changes focused, readable, and covered by automated tests in `tests/`.
- Never commit secrets, `.env` files, database snapshots, host-specific credentials, or editor backup files (`*.bak`).
- Ensure all new or modified Python code passes `ruff` and `bandit` cleanly without introducing vulnerable dependencies.
- Preserve accessibility (semantic landmarks, keyboard focus visibility, alt attributes) and existing visual styling.
- Update `README.md`, `docs/ARCHITECTURE.md`, and `CHANGELOG.md` when behavior, configuration, or architecture changes.
