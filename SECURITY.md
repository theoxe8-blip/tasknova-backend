# Security Policy

## Reporting a vulnerability

If you find a security vulnerability in TaskNova BD Backend, please report
it privately by email to **theoxe8@gmail.com** instead of opening a public
issue. Include a description of the issue and steps to reproduce it.

We will acknowledge your report and work on a fix before any public
disclosure.

## Configuration safety

- Production secrets (`TASKNOVA_ADMIN_KEY`, `DATABASE_URL`) must be provided
  through environment variables and are never stored in this repository.
- `TASKNOVA_DEV=1` enables a development-only auth fallback for local
  testing. It must never be enabled on a deployed service.
