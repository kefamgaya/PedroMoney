# Contributing

Thanks for helping improve Pedro. Keep changes focused, tested, and easy to review.

## Local Setup

```bash
git clone https://github.com/kefamgaya/Pedro.git
cd Pedro
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Fill `.env` with your own Telegram, Appwrite, LLM, and Qdrant credentials.

## Development Checks

Run tests before opening a pull request:

```bash
python -m pytest
```

Ruff is configured for the project and recommended for new or touched files:

```bash
python -m ruff check path/to/file.py
```

## Pull Requests

- Keep PRs small and scoped to one problem.
- Add or update tests for behavior changes.
- Do not commit secrets, `.env`, cache folders, virtualenvs, or generated build output.
- Explain user-visible behavior changes in the PR description.

## Project Notes

Pedro is designed as a single-owner personal finance agent. Changes that alter safety gates, destructive operations, webhook validation, or money calculations should be reviewed carefully and covered by tests.
