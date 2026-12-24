# TaskNova BD — Backend

FastAPI backend for **TaskNova BD**, a micro-task and rewards app built for users in Bangladesh. Users complete small tasks, earn points, and withdraw earnings through local payment methods (bKash / Nagad).

## Features

- **Points economy** — earn points from tasks, with server-side balance tracking
- **Wallet & withdrawals** — withdrawal requests via bKash and Nagad
- **Referral system** — invite friends and earn referral rewards
- **Premium membership** — premium tier with extra earning options
- **Gift codes** — redeemable codes for bonus points
- **Admin endpoints** — protected by an environment-variable admin key
- **Static pages** — privacy policy, terms, and account-deletion pages served by the API

## Tech stack

- [FastAPI](https://fastapi.tiangolo.com/) (Python)
- Render deployment blueprint (`render.yaml`)
- Environment-based configuration — no secrets in code

## Run locally

```bash
pip install -r requirements.txt
TASKNOVA_DEV=1 uvicorn app.main:app --reload
```

`TASKNOVA_DEV=1` enables a development-only auth fallback for local testing. **Never enable it in production** — in production the admin key must come from the `TASKNOVA_ADMIN_KEY` environment variable.

## Configuration

| Variable | Purpose |
|---|---|
| `TASKNOVA_ADMIN_KEY` | Admin API key (production) |
| `DATABASE_URL` | Database connection string |
| `TASKNOVA_DEV` | Local development mode only (`1` = on) |

## Roadmap

- PostgreSQL persistence
- Firebase ID-token verification
- Fraud and abuse rules for task completion
- Automated tests and CI

## License

MIT — see [LICENSE](LICENSE).

Maintained by [MD RUBEL KHAN](https://github.com/theoxe8-blip).
