"""
TaskNova BD — FastAPI backend (dev skeleton v0.1)

Rules locked from the blueprint (MASTER_PLAN.md):
- The SERVER is the only writer of points/balance. The app only sends requests.
- Every request carries a Firebase ID Token (production). In DEV mode
  (TASKNOVA_DEV=1) a token of the form "dev:<uid>" is accepted so the whole
  flow can be tested locally before Firebase is wired.
- Daily caps + cooldowns are enforced here, never in the app.
- Every point movement is written to an append-only ledger.

Run (dev):
    TASKNOVA_DEV=1 uvicorn app.main:app --reload --port 8000
"""
import json
import os
import random
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

DEV_MODE = os.environ.get("TASKNOVA_DEV") == "1"
ADMIN_KEY = os.environ.get("TASKNOVA_ADMIN_KEY", "dev-admin" if DEV_MODE else "")
TZ = ZoneInfo("Asia/Dhaka")
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "tasknova.db"

DEFAULT_CONFIG = {
    "points_per_taka": 1000,      # 1000 points = 1 Taka
    "video_points": 10,           # per rewarded video (Unity)
    "video_daily_cap": 20,
    "video_cooldown_sec": 60,
    "checkin_base_points": 20,    # day1; grows with streak, capped
    "checkin_step_points": 15,
    "checkin_max_points": 100,
    "spin_free_per_day": 1,
    # --- Economy v2 (owner decisions 2026-11-10; supersedes blueprint values) ---
    "min_withdraw_taka": 105,          # gross minimum; user receives gross - fee
    "withdraw_fee_taka": 5,
    "premium_price_taka": 79,
    "ref_normal_referrer_taka": 10,    # locked until referee's first PAID withdrawal
    "ref_normal_referee_taka": 25,     # locked until own first PAID withdrawal
    "ref_premium_referrer_taka": 20,   # paid (spendable) when referee's Premium is approved
    "ref_premium_referee_taka": 30,    # paid (spendable) when own Premium is approved
    "maintenance": 0,
    "min_app_version": "1.0.0",
    # --- Game parity with the client (Rewards.kt) ---
    "puzzle_points": 20, "puzzle_daily_cap": 5,
    "calc_per_question": 2, "calc_rounds_daily_cap": 5,
    "snake_per_apple": 1, "snake_game_cap": 15,
    "challenge_points": 15, "mission_bonus": 50, "spin_daily_cap": 3,
    # --- Launch Boost (v207; first-payout promo, mirrored from the client) ---
    "boost_days": 7, "welcome_bonus_points": 5000,
    "boost_checkin_cycle": "1000,1500,2000,2500,3000,4000,5000",
    "boost_video_points": 1000, "boost_puzzle_points": 1000,
    "boost_calc_per_question": 80, "boost_snake_per_apple": 40,
    "boost_challenge_points": 3000, "boost_mission_bonus": 5000,
}

app = FastAPI(title="TaskNova BD API", version="0.1.0")


# ---------------------------------------------------------------- db helpers
def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS users(
                uid TEXT PRIMARY KEY, name TEXT, email TEXT,
                points INTEGER NOT NULL DEFAULT 0, xp INTEGER NOT NULL DEFAULT 0,
                level INTEGER NOT NULL DEFAULT 1, streak INTEGER NOT NULL DEFAULT 0,
                last_checkin TEXT, ref_code TEXT UNIQUE, referred_by TEXT,
                device_id TEXT, status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ledger(
                id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL,
                type TEXT NOT NULL, points INTEGER NOT NULL,
                meta TEXT, created_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS claims(
                id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL,
                type TEXT NOT NULL, points INTEGER NOT NULL,
                day TEXT NOT NULL, created_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS referrals(
                id INTEGER PRIMARY KEY AUTOINCREMENT, referrer_uid TEXT NOT NULL,
                referee_uid TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS withdrawals(
                id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL,
                method TEXT NOT NULL, account TEXT NOT NULL,
                amount_taka REAL NOT NULL, points_cost INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS premium_claims(
                id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL,
                method TEXT NOT NULL, trxid TEXT NOT NULL UNIQUE,
                amount_taka REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS gift_codes(
                id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE,
                points INTEGER NOT NULL, max_uses INTEGER NOT NULL DEFAULT 1,
                used_count INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS gift_redemptions(
                id INTEGER PRIMARY KEY AUTOINCREMENT, code_id INTEGER NOT NULL,
                uid TEXT NOT NULL, created_at INTEGER NOT NULL,
                UNIQUE(code_id, uid));
            """
        )
        # --- Economy v2 migrations (idempotent; safe on the v0.1 dev DB) ---
        def _add_col(table, col, ddl):
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
            if col not in cols:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
        _add_col("users", "is_premium", "is_premium INTEGER NOT NULL DEFAULT 0")
        _add_col("users", "premium_since", "premium_since TEXT")
        _add_col("users", "bonus_locked_points", "bonus_locked_points INTEGER NOT NULL DEFAULT 0")
        _add_col("referrals", "kind", "kind TEXT NOT NULL DEFAULT 'normal'")
        _add_col("referrals", "bonus_referrer", "bonus_referrer INTEGER NOT NULL DEFAULT 0")
        _add_col("referrals", "bonus_referee", "bonus_referee INTEGER NOT NULL DEFAULT 0")
        _add_col("referrals", "unlocked", "unlocked INTEGER NOT NULL DEFAULT 0")
        _add_col("referrals", "premium_bonus_paid", "premium_bonus_paid INTEGER NOT NULL DEFAULT 0")
        _add_col("withdrawals", "fee_taka", "fee_taka REAL NOT NULL DEFAULT 0")
        _add_col("withdrawals", "net_taka", "net_taka REAL")
        # v0.1 stored min withdraw 50; v2 minimum is 105 (owner 2026-11-10)
        c.execute("UPDATE config SET value='105' WHERE key='min_withdraw_taka' AND value='50'")
        c.execute("DELETE FROM config WHERE key='referral_l2_percent'")
        for k, v in DEFAULT_CONFIG.items():
            c.execute("INSERT OR IGNORE INTO config(key,value) VALUES(?,?)", (k, str(v)))
        # v211: idempotency keys for claim endpoints (see idem_replay below)
        c.execute("CREATE TABLE IF NOT EXISTS idem_keys("
                  "uid TEXT NOT NULL, key TEXT NOT NULL, endpoint TEXT NOT NULL,"
                  " result TEXT NOT NULL, created_at INTEGER NOT NULL,"
                  " UNIQUE(uid, key))")


init_db()  # idempotent; also covers test clients that skip startup events


@app.on_event("startup")
def _startup() -> None:
    init_db()


def cfg(key: str):
    with db() as c:
        row = c.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    raw = row["value"] if row else str(DEFAULT_CONFIG[key])
    return int(raw) if isinstance(DEFAULT_CONFIG[key], int) else raw


def today() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d")


def credit(uid: str, type_: str, points: int, meta: str = "") -> int:
    """The ONLY way points move. Writes ledger + claim + user balance atomically."""
    now = int(time.time())
    with db() as c:
        c.execute("UPDATE users SET points = points + ?, xp = xp + ? WHERE uid=?",
                  (points, max(points, 0), uid))
        c.execute("INSERT INTO ledger(uid,type,points,meta,created_at) VALUES(?,?,?,?,?)",
                  (uid, type_, points, meta, now))
        c.execute("INSERT INTO claims(uid,type,points,day,created_at) VALUES(?,?,?,?,?)",
                  (uid, type_, points, today(), now))
        row = c.execute("SELECT points FROM users WHERE uid=?", (uid,)).fetchone()
    return row["points"]


def lock_credit(uid: str, points: int, meta: str = "") -> int:
    """Credit LOCKED bonus points (referral bonuses). Locked points are visible
    to the user but NOT spendable and never count toward withdrawals until an
    unlock event moves them into the spendable balance via credit()."""
    now = int(time.time())
    with db() as c:
        c.execute("UPDATE users SET bonus_locked_points = bonus_locked_points + ? WHERE uid=?",
                  (points, uid))
        c.execute("INSERT INTO ledger(uid,type,points,meta,created_at) VALUES(?,?,?,?,?)",
                  (uid, "bonus_locked", points, meta, now))
        row = c.execute("SELECT bonus_locked_points FROM users WHERE uid=?", (uid,)).fetchone()
    return row["bonus_locked_points"]


def unlock_referral_bonus(referee_uid: str) -> bool:
    """Owner rule (2026-11-10): normal-referral bonuses unlock when the referred
    friend's FIRST withdrawal is PAID. Moves both sides' locked bonuses into
    spendable points. Returns True if an unlock happened."""
    with db() as c:
        ref = c.execute(
            "SELECT * FROM referrals WHERE referee_uid=? AND kind='normal' AND unlocked=0",
            (referee_uid,)).fetchone()
        if not ref:
            return False
        c.execute("UPDATE referrals SET unlocked=1 WHERE id=?", (ref["id"],))
    if ref["bonus_referrer"]:
        with db() as c:
            c.execute("UPDATE users SET bonus_locked_points = bonus_locked_points - ? WHERE uid=?",
                      (ref["bonus_referrer"], ref["referrer_uid"]))
        credit(ref["referrer_uid"], "referral_bonus_unlock", ref["bonus_referrer"],
               f"referee {referee_uid} first withdrawal paid")
    if ref["bonus_referee"]:
        with db() as c:
            c.execute("UPDATE users SET bonus_locked_points = bonus_locked_points - ? WHERE uid=?",
                      (ref["bonus_referee"], referee_uid))
        credit(referee_uid, "referral_bonus_unlock", ref["bonus_referee"],
               "own first withdrawal paid")
    return True


# ---------------------------------------------------------------- idempotency (v211)
def idem_replay(uid: str, key: str):
    """Stored result for (uid, key), flagged as a replay - or None."""
    if not key:
        return None
    with db() as c:
        r = c.execute("SELECT result FROM idem_keys WHERE uid=? AND key=?",
                      (uid, key)).fetchone()
    if not r:
        return None
    out = json.loads(r["result"])
    out["replayed"] = True
    return out


def idem_store(uid: str, key: str, endpoint: str, result: dict) -> None:
    if not key:
        return
    with db() as c:
        c.execute("INSERT OR IGNORE INTO idem_keys(uid,key,endpoint,result,created_at)"
                  " VALUES(?,?,?,?,?)",
                  (uid, key, endpoint, json.dumps(result), int(time.time())))


# ---------------------------------------------------------------- auth
def current_uid(authorization: str = Header(default="")) -> str:
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Missing bearer token")
    token = authorization[7:]
    if DEV_MODE and token.startswith("dev:"):
        return token[4:]
    # PRODUCTION (v209): verify the Firebase ID Token with the Admin SDK.
    # Fails CLOSED: any problem (bad/expired/revoked token, SDK or credential
    # missing) is a 401 - never an accept, never a 5xx leak of internals.
    try:
        import firebase_admin
        from firebase_admin import auth as fb_auth
        if not firebase_admin._apps:
            # Uses GOOGLE_APPLICATION_CREDENTIALS (service-account JSON path).
            firebase_admin.initialize_app()
        decoded = fb_auth.verify_id_token(token, check_revoked=True)
        return decoded["uid"]
    except Exception:
        raise HTTPException(401, "Invalid or expired token")


def get_user(uid: str) -> sqlite3.Row:
    with db() as c:
        row = c.execute("SELECT * FROM users WHERE uid=?", (uid,)).fetchone()
    if not row:
        raise HTTPException(404, "User not registered")
    if row["status"] != "active":
        raise HTTPException(403, "Account is banned")
    return row


# ---------------------------------------------------------------- models
class RegisterIn(BaseModel):
    name: str
    email: str = ""
    ref_code: str = ""
    device_id: str = ""


class WithdrawIn(BaseModel):
    method: str  # bkash | nagad | rocket
    account: str
    amount_taka: float


class PremiumClaimIn(BaseModel):
    method: str  # bkash | nagad (personal Send Money)
    trxid: str


class GiftRedeemIn(BaseModel):
    code: str


class GiftCodeCreateIn(BaseModel):
    code: str = ""        # empty -> server generates one
    points: int           # points each redemption grants
    max_uses: int = 1


# ---------------------------------------------------------------- endpoints
@app.get("/health")
def health():
    return {"ok": True, "app": "TaskNova BD", "dev_mode": DEV_MODE, "day": today()}


_STATIC_DIR = Path(__file__).parent / "static"


@app.get("/privacy")
def privacy_page():
    from fastapi.responses import FileResponse
    return FileResponse(_STATIC_DIR / "privacy.html", media_type="text/html")


@app.get("/terms")
def terms_page():
    from fastapi.responses import FileResponse
    return FileResponse(_STATIC_DIR / "terms.html", media_type="text/html")


@app.get("/delete-account")
def delete_account_page():
    """v224: Play requires a public web resource for deletion requests."""
    from fastapi.responses import FileResponse
    return FileResponse(_STATIC_DIR / "delete_account.html", media_type="text/html")


@app.delete("/account")
def delete_account(uid: str = Depends(current_uid)):
    """v224 (supersedes v212's 409 rule): deletion always proceeds - Play
    policy does not accept freezing an account instead of deleting it.
    A pending withdrawal is CANCELLED, and the minimal transaction
    records (withdrawals, premium_claims) are retained ANONYMISED -
    uid replaced, payout number scrubbed - for fraud/legal audit, as
    disclosed on the /delete-account page. Everything else is removed."""
    get_user(uid)
    with db() as c:
        c.execute("UPDATE withdrawals SET status='cancelled' "
                  "WHERE uid=? AND status='pending'", (uid,))
        c.execute("UPDATE withdrawals SET uid='deleted', account='' WHERE uid=?",
                  (uid,))
        c.execute("UPDATE premium_claims SET uid='deleted' WHERE uid=?", (uid,))
        for table in ("ledger", "claims", "idem_keys", "gift_redemptions"):
            c.execute(f"DELETE FROM {table} WHERE uid=?", (uid,))
        c.execute("DELETE FROM referrals WHERE referrer_uid=? OR referee_uid=?",
                  (uid, uid))
        c.execute("DELETE FROM users WHERE uid=?", (uid,))
    return {"deleted": True}


@app.get("/config")
def public_config():
    keys = ["points_per_taka", "video_points", "video_daily_cap", "video_cooldown_sec",
            "min_withdraw_taka", "withdraw_fee_taka", "premium_price_taka",
            "maintenance", "min_app_version",
            "puzzle_points", "challenge_points", "mission_bonus",
            "boost_days", "welcome_bonus_points", "boost_video_points",
            "boost_checkin_cycle"]
    return {k: cfg(k) for k in keys}


@app.post("/auth/register")
def register(body: RegisterIn, uid: str = Depends(current_uid)):
    ref_code = "TN-" + uid.replace("-", "")[:6].upper()
    with db() as c:
        exists = c.execute("SELECT uid, ref_code FROM users WHERE uid=?", (uid,)).fetchone()
        if exists:
            return {"uid": uid, "ref_code": exists["ref_code"], "already": True}
        if body.device_id:
            same = c.execute("SELECT COUNT(*) n FROM users WHERE device_id=?",
                             (body.device_id,)).fetchone()
            if same["n"] >= 3:
                raise HTTPException(429, "Too many accounts on this device")
        referrer = None
        if body.ref_code:
            r = c.execute("SELECT uid FROM users WHERE ref_code=?", (body.ref_code,)).fetchone()
            if r and r["uid"] != uid:
                referrer = r["uid"]
        c.execute(
            "INSERT INTO users(uid,name,email,ref_code,referred_by,device_id,created_at) VALUES(?,?,?,?,?,?,?)",
            (uid, body.name, body.email, ref_code, referrer, body.device_id,
             datetime.now(TZ).isoformat()))
        bonus_ref = bonus_new = 0
        if referrer:
            rate = cfg("points_per_taka")
            bonus_ref = cfg("ref_normal_referrer_taka") * rate
            bonus_new = cfg("ref_normal_referee_taka") * rate
            c.execute(
                "INSERT INTO referrals(referrer_uid,referee_uid,kind,bonus_referrer,bonus_referee,created_at)"
                " VALUES(?,?,'normal',?,?,?)",
                (referrer, uid, bonus_ref, bonus_new, int(time.time())))
    if referrer:
        # Referral v2: bonuses start LOCKED (anti-farming). They unlock only when
        # the new friend's first withdrawal is actually PAID (see unlock_referral_bonus).
        lock_credit(referrer, bonus_ref, f"referral of {uid} (locked)")
        lock_credit(uid, bonus_new, "welcome bonus (locked)")
    return {"uid": uid, "ref_code": ref_code, "referred_by": referrer}


@app.get("/me")
def me(uid: str = Depends(current_uid)):
    u = get_user(uid)
    out = {k: u[k] for k in ("uid", "name", "email", "points", "xp", "level",
                             "streak", "ref_code", "status")}
    out["is_premium"] = bool(u["is_premium"])
    out["bonus_locked_points"] = u["bonus_locked_points"]
    out["bonus_locked_taka"] = round(u["bonus_locked_points"] / cfg("points_per_taka"), 2)
    return out


@app.post("/checkin")
def checkin(uid: str = Depends(current_uid), x_claim_key: str = Header(default="")):
    replay = idem_replay(uid, x_claim_key)
    if replay is not None:
        return replay
    u = get_user(uid)
    t = today()
    if u["last_checkin"] == t:
        raise HTTPException(409, "Already checked in today")
    yesterday = (datetime.now(TZ) - timedelta(days=1)).strftime("%Y-%m-%d")
    streak = (u["streak"] + 1) if u["last_checkin"] == yesterday else 1
    points = min(cfg("checkin_base_points") + (streak - 1) * cfg("checkin_step_points"),
                 cfg("checkin_max_points"))
    with db() as c:
        c.execute("UPDATE users SET streak=?, last_checkin=? WHERE uid=?", (streak, t, uid))
    balance = credit(uid, "checkin", points, f"streak_day_{streak}")
    result = {"points_added": points, "streak": streak, "balance": balance}
    idem_store(uid, x_claim_key, "/checkin", result)
    return result


@app.post("/claim/video")
def claim_video(uid: str = Depends(current_uid), x_claim_key: str = Header(default="")):
    replay = idem_replay(uid, x_claim_key)
    if replay is not None:
        return replay
    """Rewarded video (Unity). In production this credit happens ONLY from the
    Unity SSV server callback; this endpoint exists for dev/testing of caps."""
    get_user(uid)
    with db() as c:
        row = c.execute(
            "SELECT COUNT(*) n, MAX(created_at) last FROM claims WHERE uid=? AND type='video' AND day=?",
            (uid, today())).fetchone()
    if row["n"] >= cfg("video_daily_cap"):
        raise HTTPException(429, "Daily video cap reached")
    if row["last"] and int(time.time()) - row["last"] < cfg("video_cooldown_sec"):
        raise HTTPException(429, "Cooldown active")
    balance = credit(uid, "video", cfg("video_points"), "unity_rewarded")
    result = {"points_added": cfg("video_points"), "balance": balance,
              "today_count": row["n"] + 1}
    idem_store(uid, x_claim_key, "/claim/video", result)
    return result


@app.post("/spin")
def spin(uid: str = Depends(current_uid), x_claim_key: str = Header(default="")):
    replay = idem_replay(uid, x_claim_key)
    if replay is not None:
        return replay
    get_user(uid)
    with db() as c:
        row = c.execute("SELECT COUNT(*) n FROM claims WHERE uid=? AND type='spin' AND day=?",
                        (uid, today())).fetchone()
    if row["n"] >= cfg("spin_free_per_day"):
        raise HTTPException(429, "No free spins left today (watch a rewarded video for more)")
    points = random.choice([5, 5, 10, 10, 15, 20, 50])
    balance = credit(uid, "spin", points, "daily_free_spin")
    result = {"points_added": points, "balance": balance}
    idem_store(uid, x_claim_key, "/spin", result)
    return result


@app.get("/wallet")
def wallet(uid: str = Depends(current_uid)):
    u = get_user(uid)
    with db() as c:
        rows = c.execute("SELECT type,points,created_at FROM ledger WHERE uid=? ORDER BY id DESC LIMIT 20",
                         (uid,)).fetchall()
    return {"points": u["points"],
            "balance_taka": round(u["points"] / cfg("points_per_taka"), 2),
            "bonus_locked_points": u["bonus_locked_points"],
            "bonus_locked_taka": round(u["bonus_locked_points"] / cfg("points_per_taka"), 2),
            "is_premium": bool(u["is_premium"]),
            "history": [dict(r) for r in rows]}


@app.post("/premium/claim")
def premium_claim(body: PremiumClaimIn, uid: str = Depends(current_uid)):
    """Premium = a FEATURE subscription (owner model, 2026-11-10): the user pays
    the price by bKash/Nagad personal Send Money, submits the TrxID here, and an
    admin verifies it manually. Approval sets the Premium badge/status."""
    u = get_user(uid)
    if u["is_premium"]:
        raise HTTPException(409, "Already a Premium member")
    if body.method not in ("bkash", "nagad"):
        raise HTTPException(422, "Method must be bkash or nagad")
    trxid = body.trxid.strip().upper()
    if len(trxid) < 6:
        raise HTTPException(422, "Transaction ID looks too short")
    with db() as c:
        dupe = c.execute("SELECT id FROM premium_claims WHERE trxid=?", (trxid,)).fetchone()
        if dupe:
            raise HTTPException(409, "This Transaction ID was already submitted")
        pending = c.execute(
            "SELECT id FROM premium_claims WHERE uid=? AND status='pending'", (uid,)).fetchone()
        if pending:
            raise HTTPException(409, "You already have a Premium claim waiting for review")
        cur = c.execute(
            "INSERT INTO premium_claims(uid,method,trxid,amount_taka,created_at) VALUES(?,?,?,?,?)",
            (uid, body.method, trxid, cfg("premium_price_taka"), int(time.time())))
        cid = cur.lastrowid
    return {"claim_id": cid, "status": "pending",
            "amount_taka": cfg("premium_price_taka")}


@app.post("/admin/premium/{cid}/{action}")
def admin_premium(cid: int, action: str, x_admin_key: str = Header(default="")):
    if not ADMIN_KEY or x_admin_key != ADMIN_KEY:
        raise HTTPException(403, "Admin key required")
    if action not in ("approve", "reject"):
        raise HTTPException(422, "action must be approve or reject")
    with db() as c:
        claim = c.execute("SELECT * FROM premium_claims WHERE id=?", (cid,)).fetchone()
        if not claim or claim["status"] != "pending":
            raise HTTPException(404, "Pending premium claim not found")
        c.execute("UPDATE premium_claims SET status=? WHERE id=?",
                  ("approved" if action == "approve" else "rejected", cid))
    if action == "reject":
        return {"claim_id": cid, "status": "rejected"}
    uid = claim["uid"]
    with db() as c:
        c.execute("UPDATE users SET is_premium=1, premium_since=? WHERE uid=?",
                  (datetime.now(TZ).isoformat(), uid))
        ref = c.execute(
            "SELECT * FROM referrals WHERE referee_uid=? AND premium_bonus_paid=0",
            (uid,)).fetchone()
        if ref:
            # NOTE: kind stays 'normal' — the LOCKED normal bonuses must still be
            # able to unlock at the first paid withdrawal via unlock_referral_bonus.
            c.execute("UPDATE referrals SET premium_bonus_paid=1 WHERE id=?", (ref["id"],))
    if ref:
        # Premium referral (owner rule): bonuses are SPENDABLE immediately —
        # the friend's real Premium purchase is the qualifying action.
        rate = cfg("points_per_taka")
        credit(ref["referrer_uid"], "referral_premium_bonus",
               cfg("ref_premium_referrer_taka") * rate, f"premium referral of {uid}")
        credit(uid, "referral_premium_bonus",
               cfg("ref_premium_referee_taka") * rate, "premium welcome bonus")
    return {"claim_id": cid, "status": "approved", "uid": uid, "is_premium": True}


@app.post("/gift/redeem")
def gift_redeem(body: GiftRedeemIn, uid: str = Depends(current_uid)):
    """Gift Code redeem — Premium-only (owner, 2026-11-10). Codes are handed out
    via the Telegram channel; the server enforces premium status, per-user
    one-time use and the code's total use cap."""
    u = get_user(uid)
    if not u["is_premium"]:
        raise HTTPException(403, "PREMIUM_REQUIRED: Gift Code is for Premium members only")
    code = body.code.strip().upper()
    with db() as c:
        g = c.execute("SELECT * FROM gift_codes WHERE code=? AND active=1", (code,)).fetchone()
        if not g:
            raise HTTPException(404, "Invalid gift code")
        if g["used_count"] >= g["max_uses"]:
            raise HTTPException(409, "This gift code has been fully used")
        prior = c.execute("SELECT id FROM gift_redemptions WHERE code_id=? AND uid=?",
                          (g["id"], uid)).fetchone()
        if prior:
            raise HTTPException(409, "You already redeemed this code")
        try:
            c.execute("INSERT INTO gift_redemptions(code_id,uid,created_at) VALUES(?,?,?)",
                      (g["id"], uid, int(time.time())))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "You already redeemed this code")
        c.execute("UPDATE gift_codes SET used_count = used_count + 1 WHERE id=?", (g["id"],))
    balance = credit(uid, "gift_code", g["points"], f"code {code}")
    return {"points_added": g["points"], "balance": balance}


@app.post("/admin/gift-codes")
def admin_gift_create(body: GiftCodeCreateIn, x_admin_key: str = Header(default="")):
    if not ADMIN_KEY or x_admin_key != ADMIN_KEY:
        raise HTTPException(403, "Admin key required")
    if body.points <= 0 or body.max_uses < 1:
        raise HTTPException(422, "points must be > 0 and max_uses >= 1")
    code = body.code.strip().upper()
    if not code:
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        code = "TN-" + "".join(random.choice(alphabet) for _ in range(8))
    with db() as c:
        dupe = c.execute("SELECT id FROM gift_codes WHERE code=?", (code,)).fetchone()
        if dupe:
            raise HTTPException(409, "Gift code already exists")
        cur = c.execute(
            "INSERT INTO gift_codes(code,points,max_uses,created_at) VALUES(?,?,?,?)",
            (code, body.points, body.max_uses, int(time.time())))
        cid = cur.lastrowid
    return {"id": cid, "code": code, "points": body.points, "max_uses": body.max_uses}


@app.get("/admin/gift-codes")
def admin_gift_list(x_admin_key: str = Header(default="")):
    if not ADMIN_KEY or x_admin_key != ADMIN_KEY:
        raise HTTPException(403, "Admin key required")
    with db() as c:
        rows = c.execute("SELECT * FROM gift_codes ORDER BY id DESC").fetchall()
    return {"codes": [dict(r) for r in rows]}


@app.post("/withdraw")
def withdraw(body: WithdrawIn, uid: str = Depends(current_uid)):
    u = get_user(uid)
    if body.method not in ("bkash", "nagad", "rocket"):
        raise HTTPException(422, "Method must be bkash, nagad or rocket")
    if body.amount_taka < cfg("min_withdraw_taka"):
        raise HTTPException(422, f"Minimum withdraw is {cfg('min_withdraw_taka')} Taka")
    # First-withdrawal Premium gate (owner, 2026-11-10): disclosed upfront in the
    # app's Terms/Wallet/Premium screens. Free users may earn without limit, but
    # the first payout requires an activated (Premium) account.
    if not u["is_premium"]:
        with db() as c:
            paid = c.execute(
                "SELECT COUNT(*) n FROM withdrawals WHERE uid=? AND status='paid'",
                (uid,)).fetchone()
        if paid["n"] == 0:
            raise HTTPException(403, "PREMIUM_REQUIRED: activate Premium (one-time) "
                                     "before your first withdrawal")
    fee = cfg("withdraw_fee_taka")
    net = body.amount_taka - fee
    cost = int(body.amount_taka * cfg("points_per_taka"))
    if u["points"] < cost:
        raise HTTPException(422, "Insufficient points")
    balance = credit(uid, "withdraw_hold", -cost, f"{body.method}:{body.account}")
    with db() as c:
        cur = c.execute(
            "INSERT INTO withdrawals(uid,method,account,amount_taka,points_cost,fee_taka,net_taka,created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (uid, body.method, body.account, body.amount_taka, cost, fee, net, int(time.time())))
        wid = cur.lastrowid
    return {"withdrawal_id": wid, "status": "pending", "balance": balance,
            "gross_taka": body.amount_taka, "fee_taka": fee, "net_taka": net}


@app.post("/admin/withdrawals/{wid}/{action}")
def admin_withdrawal(wid: int, action: str, x_admin_key: str = Header(default="")):
    if not ADMIN_KEY or x_admin_key != ADMIN_KEY:
        raise HTTPException(403, "Admin key required")
    if action not in ("approve", "reject"):
        raise HTTPException(422, "action must be approve or reject")
    with db() as c:
        w = c.execute("SELECT * FROM withdrawals WHERE id=?", (wid,)).fetchone()
        if not w or w["status"] != "pending":
            raise HTTPException(404, "Pending withdrawal not found")
        c.execute("UPDATE withdrawals SET status=? WHERE id=?",
                  ("paid" if action == "approve" else "rejected", wid))
    if action == "reject":
        credit(w["uid"], "withdraw_refund", w["points_cost"], f"withdrawal_{wid}_rejected")
        return {"withdrawal_id": wid, "status": "rejected"}
    # Approved = PAID. If this is the user's first-ever paid withdrawal, the
    # locked normal-referral bonuses (both sides) unlock now (owner rule).
    with db() as c:
        paid_count = c.execute(
            "SELECT COUNT(*) n FROM withdrawals WHERE uid=? AND status='paid'",
            (w["uid"],)).fetchone()["n"]
    unlocked = unlock_referral_bonus(w["uid"]) if paid_count == 1 else False
    return {"withdrawal_id": wid, "status": "paid", "referral_bonus_unlocked": unlocked}


@app.get("/leaderboard")
def leaderboard():
    with db() as c:
        rows = c.execute(
            "SELECT name, xp FROM users WHERE status='active' ORDER BY xp DESC LIMIT 10").fetchall()
    masked = [{"name": (r["name"][:3] + "***") if r["name"] else "User", "xp": r["xp"]} for r in rows]
    return {"top": masked}
