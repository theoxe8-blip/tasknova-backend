# TaskNova BD — Backend (FastAPI)

Dev skeleton v0.1 — built & smoke-tested locally 2026-11-10 (13/13 checks pass).
Economy v2 added 2026-11-10 (owner decisions) — `tests/smoke_test_v2.py`, 23/23 pass; v1 suite still passes.

## Run locally
```bash
cd ~/workspace/earn_app_kodular
.venv/bin/pip install -r backend/requirements.txt   # venv already created
cd backend
TASKNOVA_DEV=1 ../.venv/bin/uvicorn app.main:app --reload --port 8000
TASKNOVA_DEV=1 ../.venv/bin/python tests/smoke_test.py
```
Dev auth: `Authorization: Bearer dev:<uid>` (e.g. `dev:user1`). Admin: header `X-Admin-Key: dev-admin`.

## Endpoints
- `GET /health`, `GET /config` — public config (rates/caps come from DB, editable)
- `POST /auth/register` {name, email, ref_code, device_id}
- `GET /me`
- `POST /checkin` — streak-based 20→100 pts, once/day (Asia/Dhaka)
- `POST /claim/video` — dev version of the rewarded claim (cap 20/day, 60s cooldown). **Production credits ONLY from the Unity SSV callback — to be wired.**
- `POST /spin` — 1 free/day
- `GET /wallet` — points, taka balance, ledger history
- `POST /withdraw` {method: bkash|nagad|rocket, account, amount_taka} — **v2: min 105 Tk gross, flat fee 5, net = gross − 5**; first-ever withdrawal requires Premium (403 `PREMIUM_REQUIRED` otherwise)
- `POST /admin/withdrawals/{id}/approve|reject` — reject refunds the hold; **approve (= paid) triggers the referral-bonus unlock when it is the user's first paid withdrawal**
- `GET /leaderboard` — top XP, names masked

## Economy v2 (owner decisions 2026-11-10)
- **Referral v2:** normal referral locks ৳10 (referrer) + ৳25 (friend) in `bonus_locked_points` — visible, NOT spendable. Both unlock into spendable points when the friend's **first withdrawal is PAID**.
- **Premium (৳79):** `POST /premium/claim` {method: bkash|nagad, trxid} → admin verifies the Send-Money TrxID → `POST /admin/premium/{id}/approve|reject`. Approval sets `is_premium` + badge data and pays the **premium-referral** bonuses spendable at once (referrer ৳20, friend ৳30) — the real purchase is the qualifying action.
- `GET /me` and `GET /wallet` expose `is_premium`, `bonus_locked_points`, `bonus_locked_taka`.
- **Gift Codes:** `POST /gift/redeem` {code} — Premium-only, one redemption per user per code, code-level use cap; `POST /admin/gift-codes` {code?, points, max_uses} creates codes (Telegram distribution), `GET /admin/gift-codes` lists usage. Tests: `tests/smoke_test_gift.py` (12/12).
- All amounts are config keys (DB-editable): `min_withdraw_taka`, `withdraw_fee_taka`, `premium_price_taka`, `ref_*_taka`.

## Production TODO (before launch)
1. Wire firebase-admin `verify_id_token` in `current_uid` (replace dev tokens).
2. Unity SSV callback endpoint as the ONLY video-credit path; remove dev claim.
3. Move DB SQLite → Firestore/Postgres per final data decision; deploy to Cloud Run.
4. Admin website (separate) calls the admin endpoints.
