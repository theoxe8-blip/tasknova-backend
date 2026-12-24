# Contributing to TaskNova BD Backend

Thanks for your interest in contributing! This project is actively maintained.

## Getting started

1. Fork the repository and clone your fork.
2. Install dependencies: `pip install -r requirements.txt`
3. Run the API locally in development mode:

   ```bash
   TASKNOVA_DEV=1 uvicorn app.main:app --reload
   ```

   Development mode enables a local-only auth fallback. Never enable
   `TASKNOVA_DEV` in production.

## Making changes

- Keep changes focused: one feature or fix per pull request.
- Never commit secrets. Configuration comes from environment variables
  (`TASKNOVA_ADMIN_KEY`, `DATABASE_URL`) — see the README.
- Match the existing code style in `app/main.py`.
- Describe what you changed and why in the pull request description.

## Reporting issues

Open a GitHub issue with steps to reproduce, the expected behaviour, and
the actual behaviour. For security issues, see [SECURITY.md](SECURITY.md)
instead of opening a public issue.

## License

By contributing, you agree that your contributions will be licensed under
the MIT License.
