# Security Policy

## Supported Versions

The `main` branch is the supported development line.

## Reporting a Vulnerability

Please do not open public issues for vulnerabilities involving secrets, webhook bypasses, data leaks, or financial-operation safety gates.

Report privately by emailing the maintainer or opening a private GitHub security advisory if available.

Include:

- A clear description of the issue.
- Steps to reproduce.
- Impact and affected configuration.
- Any relevant logs with secrets redacted.

## Secret Handling

- Never commit `.env` or real service credentials.
- Rotate Telegram, Appwrite, OpenAI-compatible, and Qdrant keys if they were exposed.
- Use a strong `TELEGRAM_WEBHOOK_SECRET` for production deployments.
