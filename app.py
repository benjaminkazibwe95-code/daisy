"""
Daisy — app.py
Built from scratch. No external "Daisy API" and no outside AI service —
this IS Daisy. She answers from her own brain (brain.py, which reads the
dictionary in processing-law-ai.jsx) and serves the index.html /
console.html UIs.

ENV VARS to set on your host (Render, etc.):
  SECRET_KEY           = any random string
  DAISY_CRAWLER        = optional, set to 1 to let Daisy keep learning from
                          Wikipedia in the background (daisy_ingest.py)
  DATABASE_URL         = optional Postgres URL — falls back to local SQLite
                          (daisy.db) if unset, so this runs with zero setup
  DAISY_API_KEY         = shared secret — TrustedBiz's /api/daisy/publish
                          must be sent this exact value to accept a publish
  TRUSTEDBIZ_API_URL   = https://trustedbiz.co.ug   (no trailing slash)
  ADMIN_KEY            = a long secret only you know. Opens /console once per browser:
                          https://YOUR-SITE/console?key=ADMIN_KEY   (without it the console is locked)
  DAISY_LIMIT_USER     = messages per window for signed-in free people (default 10)
  DAISY_LIMIT_GUEST    = messages per window for guests (default 5)
  DAISY_LIMIT_HOURS    = the window in hours (default 5, like Claude's sessions; set DAISY_WINDOW_HOURS to change every allowance)
  DAISY_IMG_FREE/PLUS/PRO  = photo or file uploads per day (default 8 / 30 / 80)
  DAISY_LIVE_MIN_FREE/PLUS/PRO = live voice minutes per day (default 3 / 10 / 20)
  ANTHROPIC_API_KEY    = your Anthropic key. Turns the big brain (Claude Sonnet) on. Leave it out and Daisy uses her own brain
  DAISY_MODEL          = claude-sonnet-5-5 (default)
  DAISY_DAILY_CALLS    = most big-brain answers per day for the whole server (default 3000), a spending safety
  DAISY_PAID_EMAILS    = comma separated account emails that get PRO while testing
  DAISY_PLUS_EMAILS    = comma separated account emails that get PLUS while testing
  DAISY_MODEL_FAST     = claude-haiku-5-5 (default): the brain for guests, Free and Plus. DAISY_MODEL (Sonnet) is Pro
  GOOGLE_PLAY_SERVICE_ACCOUNT = the whole JSON key of the Google Cloud service account that may read Play subscriptions (Render > Environment)
  PLAY_PACKAGE         = com.trustedbiz.daisy (default)
  DAISY_PRO_SONNET     = Pro messages per day on Sonnet before Pro carries on with the fast brain (default 20)
  DAISY_LOOK_FREE/PLUS/PRO = camera looks per window (default 6 / 40 / 100)
  DAISY_LIMIT_PLUS / DAISY_LIMIT_PAID = messages per day for Plus (80) / Pro (200)
  DATABASE_URL         = your free Neon Postgres link. This is what keeps accounts permanently.
  DAISY_DB_PATH        = /var/data/daisy.db   (a Render persistent disk, so accounts survive restarts)
  DAISY_CORRECTIONS_FILE = /var/data/daisy_corrections.json
"""

import os, re, json, sqlite3, secrets, string
from datetime import datetime
from functools import wraps
from pathlib import Path

import requests
import os as _os
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    _os.environ.setdefault(_v, "1")   # numpy on a small shared server runs faster with one thread

import brain
import harmony_layer
import sonnet_brain
try:                                   # Petal is optional: if her files are missing, Daisy still runs
    import petal_api
    import petal_sync
except Exception as _petal_err:
    petal_api = petal_sync = None
    print(f"[petal] disabled: {_petal_err}")
from flask import Flask, request, session, jsonify, render_template, redirect, Response, stream_with_context, send_from_directory, make_response
from werkzeug.security import generate_password_hash, check_password_hash

# ── APP ───────────────────────────────────────────────────────────────────
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 24 * 1024 * 1024   # photos and PDFs sent by the app

# ── PETAL: Daisy's own model (page, window, API). Weights are pulled from GitHub. ──
if petal_api:
    app.register_blueprint(petal_api.petal_bp)
    petal_sync.start()

# ── MEDIA ENGINE: video / image / map / TikTok cards under answers (media_engine/ + media_bp.py) ──
try:
    import media_bp
    app.register_blueprint(media_bp.bp)
    media_bp.start()
except Exception as _media_err:            # never stop Daisy from starting
    print(f"[media] disabled: {_media_err}")

DAISY_API_KEY       = os.environ.get("DAISY_API_KEY", "")
TRUSTEDBIZ_API_URL = os.environ.get("TRUSTEDBIZ_API_URL", "").rstrip("/")
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

DAISY_API_KEY       = os.environ.get("DAISY_API_KEY", "")
TRUSTEDBIZ_API_URL = os.environ.get("TRUSTEDBIZ_API_URL", "").rstrip("/")

# ── DB (SQLite by default, zero setup — swap in Postgres via DATABASE_URL
#    later the same way TrustedBiz's app.py does, if this needs to scale) ──
DB_PATH = os.environ.get("DAISY_DB_PATH", str(Path(__file__).parent / "daisy.db"))

# DATABASE_URL (a free Neon / Supabase Postgres) keeps accounts forever, even when Render restarts
# or redeploys the server. Without it Daisy falls back to the SQLite file above, which Render's
# free plan wipes.
DATABASE_URL = (os.environ.get("DATABASE_URL") or "").strip()
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]
USE_PG = DATABASE_URL.startswith("postgresql://")
if USE_PG:
    import psycopg2
    import psycopg2.extras

def _pg_sql(sql):
    """Turns the SQLite-style statements used below into Postgres ones."""
    s = sql.strip().rstrip(";")
    ignore = False
    if s.upper().startswith("INSERT OR IGNORE INTO"):
        s = "INSERT INTO" + s[len("INSERT OR IGNORE INTO"):]
        ignore = True
    s = s.replace("?", "%s")
    if ignore:
        s += " ON CONFLICT DO NOTHING"
    return s

class _PgConn:
    """Same tiny surface as the sqlite3 connection the helpers below use."""
    def __init__(self):
        self.raw = psycopg2.connect(DATABASE_URL, connect_timeout=10)
    def execute(self, sql, params=()):
        cur = self.raw.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(_pg_sql(sql), tuple(params))
        return cur
    def commit(self):
        self.raw.commit()
    def close(self):
        try:
            self.raw.close()
        except Exception:
            pass

def get_db():
    if USE_PG:
        return _PgConn()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def _add_col(conn, table, col, decl):
    """Adds a column to an existing table once (SQLite has no IF NOT EXISTS for columns)."""
    try:
        if USE_PG:
            conn.execute("ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s %s" % (table, col, decl))
        else:
            have = [r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()]
            if col not in have:
                conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, decl))
    except Exception as e:
        print("migration note:", table, col, e)

def init_db():
    conn = get_db()
    script = """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT, email TEXT UNIQUE, password TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT, owner_id INTEGER, share_code TEXT UNIQUE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS project_members (
        project_id INTEGER, user_id INTEGER,
        PRIMARY KEY (project_id, user_id)
    );
    CREATE TABLE IF NOT EXISTS chats (
        id TEXT PRIMARY KEY,
        project_id INTEGER, owner_id INTEGER,
        title TEXT, messages TEXT DEFAULT '[]',
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER, question TEXT, answer TEXT, reason TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS user_data (
        user_id INTEGER PRIMARY KEY,
        memory TEXT DEFAULT '', memory_ms BIGINT DEFAULT 0,
        avatar TEXT DEFAULT '', avatar_ms BIGINT DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS sync_chats (
        id TEXT PRIMARY KEY, owner_id INTEGER, title TEXT,
        messages TEXT DEFAULT '[]', updated_ms BIGINT DEFAULT 0, deleted INTEGER DEFAULT 0,
        server_ms BIGINT DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS purchases (
        token TEXT PRIMARY KEY, user_id INTEGER, product_id TEXT, tier TEXT,
        expiry_ms BIGINT DEFAULT 0, state TEXT, checked_ms BIGINT DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS usage_hits (
        key TEXT, kind TEXT, ts_ms BIGINT
    );
    CREATE INDEX IF NOT EXISTS idx_usage_hits ON usage_hits (key, kind, ts_ms);
    CREATE TABLE IF NOT EXISTS stats (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        words INTEGER DEFAULT 0, ingest_cycles INTEGER DEFAULT 0,
        last_ingest TEXT, log_tail TEXT DEFAULT '[]'
    );
    """
    if USE_PG:
        for stmt in script.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY").split(";"):
            if stmt.strip():
                conn.execute(stmt)
    else:
        conn.executescript(script)
    conn.execute("INSERT OR IGNORE INTO stats (id, words, ingest_cycles, log_tail) VALUES (1,0,0,'[]')")
    _add_col(conn, "sync_chats", "server_ms", "BIGINT DEFAULT 0")
    _add_col(conn, "user_data", "settings", "TEXT DEFAULT ''")      # the person's settings (theme, voice, font...) follow the account
    _add_col(conn, "user_data", "settings_ms", "BIGINT DEFAULT 0")
    try:
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sync_owner ON sync_chats (owner_id, server_ms)")
    except Exception as e:
        print("migration note: index", e)
    _add_col(conn, "users", "google_sub", "TEXT")
    _add_col(conn, "users", "plan_tier", "TEXT")      # "plus" or "pro" while plus_until is in the future
    _add_col(conn, "users", "plus_until", "BIGINT")   # Daisy Plus is active while this (ms since 1970) is in the future
    conn.commit()
    conn.close()

init_db()

def q(sql):  # keeps '?' placeholders — kept as a hook if you swap to Postgres later
    return sql

def db_execute(sql, params=()):
    conn = get_db()
    conn.execute(sql, params)
    conn.commit()
    conn.close()

def db_fetchone(sql, params=()):
    conn = get_db()
    row = conn.execute(sql, params).fetchone()
    conn.close()
    return row

def db_fetchall(sql, params=()):
    conn = get_db()
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return rows

def db_insert(sql, params=()):
    conn = get_db()
    if USE_PG:
        cur = conn.execute(sql.strip().rstrip(";") + " RETURNING id", params)
        rid = cur.fetchone()["id"]
        conn.commit()
    else:
        cur = conn.execute(sql, params)
        conn.commit()
        rid = cur.lastrowid
    conn.close()
    return rid

def bump_stats(words_added, log_line=None):
    row = db_fetchone("SELECT * FROM stats WHERE id=1")
    log = json.loads(row["log_tail"] or "[]") if row else []
    if log_line:
        log.append(f"{datetime.utcnow().isoformat(timespec='seconds')}Z — {log_line}")
        log = log[-30:]
    db_execute(
        "UPDATE stats SET words=words+?, ingest_cycles=ingest_cycles+1, "
        "last_ingest=?, log_tail=? WHERE id=1",
        (words_added, datetime.utcnow().isoformat(timespec="seconds") + "Z", json.dumps(log))
    )

# ── AUTH HELPERS ─────────────────────────────────────────────────────────
def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    row = db_fetchone("SELECT id, name, email FROM users WHERE id=?", (uid,))
    return dict(row) if row else None

def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not session.get("user_id"):
            return jsonify({"error": "login required"}), 401
        return f(*a, **kw)
    return wrapper

# ── PAGES ─────────────────────────────────────────────────────────────────
@app.route("/")
def home():
    resp = make_response(render_template("index.html"))
    resp.headers["Cache-Control"] = "no-store"   # the page itself is never cached by the browser or a proxy
    return resp


@app.route("/version")
def version():
    """Open /version on your site to see exactly which build and which index.html the server is using."""
    p = Path(TEMPLATES_DIR) / "index.html"
    txt = p.read_text(encoding="utf-8", errors="ignore")
    return jsonify({
        "build": "fast-v8",
        "serving": str(p),
        "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat(),
        "bots_removed": "Floating bots removed" in txt,
        "word_sync": "X-Word-Marks" in txt,
    })

ADMIN_KEY = os.environ.get("ADMIN_KEY", "")

def is_admin():
    return bool(ADMIN_KEY) and session.get("admin") is True

@app.route("/console")
def console():
    key = request.args.get("key", "")
    if ADMIN_KEY and key and secrets.compare_digest(key, ADMIN_KEY):
        session["admin"] = True
        session.permanent = True
        return redirect("/console")
    if not is_admin():
        return Response("Not found", status=404)
    return render_template("console.html")

@app.route("/welcome")
def welcome():
    return render_template("landing.html")

@app.route("/privacy")
def privacy():
    return render_template("privacy.html")

@app.route("/terms")
def terms():
    return render_template("terms.html")

# ── STATIC / PWA / SEO FILES ─────────────────────────────────────────────
# These all physically live in templates/ in this project (there's no
# separate static/ folder), and the pages above reference them at a couple
# of different paths (/icons/..., /static/icons/..., /manifest.json,
# /sw.js, the Google verification file, Android's assetlinks.json) — none
# of that was wired up when app.py got rewritten, so every one of these
# was a silent 404 until now.
TEMPLATES_DIR = str(Path(__file__).parent / "templates")

@app.route("/manifest.json")
def manifest():
    return send_from_directory(TEMPLATES_DIR, "manifest.json", mimetype="application/manifest+json")

@app.route("/sw.js")
def service_worker():
    return send_from_directory(TEMPLATES_DIR, "sw.js", mimetype="application/javascript")

@app.route("/icons/<path:filename>")
@app.route("/static/icons/<path:filename>")
def icons(filename):
    return send_from_directory(TEMPLATES_DIR, filename)

@app.route("/google2c13209b099aea62.html")
def google_verification():
    return send_from_directory(TEMPLATES_DIR, "google2c13209b099aea62.html")

@app.route("/.well-known/assetlinks.json")
def assetlinks():
    return send_from_directory(TEMPLATES_DIR, "assetlinks.json", mimetype="application/json")

def _auth_input():
    """Reads email/password/name from JSON (the Android app) or a normal form (the website)."""
    if request.is_json:
        d = request.get_json(silent=True) or {}
        return True, d
    return False, request.form

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        is_json, d = _auth_input()
        email = (d.get("email") or "").strip().lower()
        password = d.get("password") or ""
        row = db_fetchone("SELECT * FROM users WHERE email=?", (email,))
        if row and not row["password"]:
            msg = "That account uses Google. Tap Continue with Google to sign in."
            if is_json:
                return jsonify({"error": msg}), 401
            return render_template("login.html", error=msg)
        if row and check_password_hash(row["password"], password):
            session["user_id"] = row["id"]
            session.permanent = True
            if is_json:
                return jsonify({"success": True, "user": {"name": row["name"], "email": row["email"], "plan": _plan_of(row)}})
            return redirect(request.args.get("next") or "/")
        if is_json:
            return jsonify({"error": "Wrong email or password."}), 401
        return render_template("login.html", error="Wrong email or password.")
    return render_template("login.html", error=None)

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        is_json, d = _auth_input()
        name = (d.get("name") or "").strip()[:100]
        email = (d.get("email") or "").strip().lower()
        password = d.get("password") or ""
        err = None
        if not email or "@" not in email or len(password) < 6:
            err = "Email and a 6+ character password are required."
        elif len(password) > 200 or len(email) > 200:
            err = "That is too long."
        elif db_fetchone("SELECT id FROM users WHERE email=?", (email,)):
            err = "That email is already registered. Try logging in."
        if err:
            if is_json:
                return jsonify({"error": err}), 400
            return render_template("login.html", error=err)
        uid = db_insert(
            "INSERT INTO users (name, email, password) VALUES (?,?,?)",
            (name, email, generate_password_hash(password))
        )
        session["user_id"] = uid
        session.permanent = True
        if is_json:
            return jsonify({"success": True, "user": {"name": name, "email": email}})
        return redirect(request.args.get("next") or "/")
    # The website has no separate register.html page, so send people to the login page.
    return render_template("login.html", error=None)

@app.route("/auth/me")
def auth_me():
    u = current_user()
    if u:
        billing_refresh(u.get("id") or session.get("user_id"))
        u["plan"] = user_tier() if user_tier() != "guest" else "free"
    return jsonify({"user": u})

@app.route("/auth/logout", methods=["POST"])
def auth_logout():
    session.pop("user_id", None)
    return jsonify({"success": True})

# ── DAISY STATUS (console + settings "stats" panel) ─────────────────────
@app.route("/daisy/status")
def daisy_status():
    row = db_fetchone("SELECT * FROM stats WHERE id=1")
    return jsonify({
        "status": "online",
        "words": brain.word_count(),
        "ingest_cycles": row["ingest_cycles"] if row else 0,
        "last_ingest": row["last_ingest"] if row else None,
        "log_tail": json.loads(row["log_tail"] or "[]") if row else [],
    })

# ── THE CORE: /ask ────────────────────────────────────────────────────────
# Daisy answers from her own brain (brain.py). No outside AI service is
# called anywhere in this file.
def sse_line(obj):
    return json.dumps(obj) + "\n"

# ── USAGE LIMITS (like ChatGPT / Claude: a rolling window, then "come back at …") ──
import threading, time as _time
LIMIT_USER  = int(os.environ.get("DAISY_LIMIT_USER", "10"))    # signed-in people: messages per window
LIMIT_GUEST = int(os.environ.get("DAISY_LIMIT_GUEST", "5"))   # not signed in: messages per window
LIMIT_HOURS = float(os.environ.get("DAISY_LIMIT_HOURS", os.environ.get("DAISY_WINDOW_HOURS", "5")))
_hits, _hits_lock = {}, threading.Lock()

PAID_EMAILS = {e.strip().lower() for e in os.environ.get("DAISY_PAID_EMAILS", "").split(",") if e.strip()}   # testing: these accounts are Pro
PLUS_EMAILS = {e.strip().lower() for e in os.environ.get("DAISY_PLUS_EMAILS", "").split(",") if e.strip()}   # testing: these accounts are Plus
WINDOW_HOURS = float(os.environ.get("DAISY_WINDOW_HOURS", "5"))   # limits renew in rolling windows like Claude (default 5 hours)
DAY_S = int(WINDOW_HOURS * 3600)   # name kept: every allowance uses this window

# Daily allowances per tier: guest / free / plus / pro.  Env names keep the old ones where they existed.
def _env_int(name, default):
    try:
        return int(os.environ.get(name, str(default)))
    except Exception:
        return default

LIVE_TURNS_PER_MIN = _env_int("DAISY_LIVE_TURNS_PER_MIN", 3)   # about 3 spoken turns a minute
CAPS = {
    "msg":  {"guest": LIMIT_GUEST, "free": LIMIT_USER, "plus": _env_int("DAISY_LIMIT_PLUS", 80), "pro": _env_int("DAISY_LIMIT_PAID", 200)},
    "img":  {"guest": 2, "free": _env_int("DAISY_IMG_FREE", 8),  "plus": _env_int("DAISY_IMG_PLUS", 30),  "pro": _env_int("DAISY_IMG_PRO", 80)},     # photo / file uploads
    "live": {"guest": 4, "free": _env_int("DAISY_LIVE_MIN_FREE", 3) * LIVE_TURNS_PER_MIN, "plus": _env_int("DAISY_LIVE_MIN_PLUS", 10) * LIVE_TURNS_PER_MIN, "pro": _env_int("DAISY_LIVE_MIN_PRO", 20) * LIVE_TURNS_PER_MIN},    # live voice: set in MINUTES per day (3 / 10 / 20), counted as turns
    "look": {"guest": 1, "free": _env_int("DAISY_LOOK_FREE", 6), "plus": _env_int("DAISY_LOOK_PLUS", 40), "pro": _env_int("DAISY_LOOK_PRO", 100)},    # camera looks
}
PRO_SONNET_PER_DAY = _env_int("DAISY_PRO_SONNET", 10)
PRO_LIVE_SONNET_PER_DAY = _env_int("DAISY_PRO_LIVE_SONNET", 15)   # Pro live turns a day on Sonnet; after that the fast brain (keeps cost safe)
# Per-tier allowances for the premium features (0 = off). Change in Render env to open them to other plans later.
PREMIUM_VOICE_PER_MONTH = {"guest": 0, "free": _env_int("DAISY_PVOICE_FREE", 0), "plus": _env_int("DAISY_PVOICE_PLUS", 0), "pro": _env_int("DAISY_PVOICE_PRO", 100)}
CLOUD_DICTATION_MIN_PER_MONTH = {"guest": 0, "free": _env_int("DAISY_DICT_FREE", 0), "plus": _env_int("DAISY_DICT_PLUS", 0), "pro": _env_int("DAISY_DICT_PRO", 150)}     # Pro messages that use the Sonnet brain each day; after that Pro carries on with the fast brain
MAX_TOKENS_BY_TIER = {"guest": 1000, "free": 1200, "plus": 1800, "pro": 2400}

def user_tier():
    """'guest', 'free', 'plus' or 'pro'. Plus and Pro come from a paid subscription (plus_until in the future) or the testing email lists."""
    uid = session.get("user_id")
    if not uid:
        return "guest"
    row = db_fetchone("SELECT email, plus_until, plan_tier FROM users WHERE id=?", (uid,))
    if not row:
        return "guest"
    email = (row["email"] or "").lower()
    if PAID_EMAILS and email in PAID_EMAILS:
        return "pro"
    if PLUS_EMAILS and email in PLUS_EMAILS:
        return "plus"
    try:
        if row["plus_until"] and int(row["plus_until"]) > int(_time.time() * 1000):
            return "pro" if (row["plan_tier"] or "").lower() == "pro" else "plus"
    except Exception:
        pass
    return "free"

def is_paid_user():
    return user_tier() in ("plus", "pro")

def cap_for(kind):
    return CAPS[kind][user_tier()]

def _limit_who():
    uid = session.get("user_id")
    if uid:
        return "u%s" % uid, cap_for("msg")
    ip = (request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "?")
    return "ip" + ip, CAPS["msg"]["guest"]

def _db_hit(key, kind, cap, window_s, n=1):
    """Counts n hits in the database, all or nothing. Returns (allowed, resets_at_epoch)."""
    now = int(_time.time() * 1000)
    start = now - int(window_s * 1000)
    conn = get_db()
    try:
        rows = conn.execute("SELECT ts_ms FROM usage_hits WHERE key=? AND kind=? AND ts_ms>? ORDER BY ts_ms",
                            (key, kind, start)).fetchall()
        if len(rows) + n > cap:
            return False, (int(rows[0]["ts_ms"]) / 1000.0 + window_s) if rows else (now / 1000.0 + window_s)
        for _k in range(n):
            conn.execute("INSERT INTO usage_hits (key, kind, ts_ms) VALUES (?,?,?)", (key, kind, now))
        if secrets.randbelow(50) == 0:   # tidy old rows now and then
            conn.execute("DELETE FROM usage_hits WHERE ts_ms<?", (now - 3 * 86400 * 1000,))
        conn.commit()
        return True, 0
    finally:
        conn.close()

def check_limit():
    """Counts this message. Returns (allowed, limit, resets_at_epoch)."""
    key, cap = _limit_who()
    try:
        ok, reset = _db_hit(key, "msg", cap, LIMIT_HOURS * 3600)
        return ok, cap, reset
    except Exception as e:
        print("limit db fallback:", e)
    return _mem_check_limit(key, cap)

def _mem_check_limit(key, cap):
    now = _time.time(); window = LIMIT_HOURS * 3600
    with _hits_lock:
        times = [x for x in _hits.get(key, []) if now - x < window]
        if len(times) >= cap:
            _hits[key] = times
            return False, cap, times[0] + window
        times.append(now)
        _hits[key] = times
        if len(_hits) > 20000:   # keep memory small
            for k in list(_hits)[:5000]:
                _hits.pop(k, None)
    return True, cap, 0

# ── GOOGLE PLAY BILLING: the app sends a purchase token, we ask Google if it is real, then upgrade the account ──
PLAY_PACKAGE = os.environ.get("PLAY_PACKAGE", "com.trustedbiz.daisy")
PLAY_PRODUCTS = {"daisy_plus_monthly": "plus", "daisy_pro_monthly": "pro"}
_play_sess = {"s": None}
_TIER_RANK = {"free": 0, "plus": 1, "pro": 2}

def _play_session():
    if _play_sess["s"] is None:
        raw = os.environ.get("GOOGLE_PLAY_SERVICE_ACCOUNT", "").strip()
        if not raw:
            return None
        from google.oauth2 import service_account          # lazy: only needed once billing is switched on
        from google.auth.transport.requests import AuthorizedSession
        creds = service_account.Credentials.from_service_account_info(
            json.loads(raw), scopes=["https://www.googleapis.com/auth/androidpublisher"])
        _play_sess["s"] = AuthorizedSession(creds)
    return _play_sess["s"]

def _play_get(token):
    """Asks Google about one subscription purchase. Returns (json_or_None, error_text_or_None)."""
    sess = _play_session()
    if sess is None:
        return None, "Billing is not switched on yet on the server."
    url = ("https://androidpublisher.googleapis.com/androidpublisher/v3/applications/%s/purchases/subscriptionsv2/tokens/%s"
           % (PLAY_PACKAGE, __import__("urllib.parse").parse.quote(token, safe="")))
    try:
        r = sess.get(url, timeout=20)
    except Exception as e:
        return None, "TEMP: Could not reach Google Play (%s). Your payment is safe; Daisy will try again." % e.__class__.__name__
    if r.status_code != 200:
        print("[billing] google said", r.status_code, r.text[:600])
        if r.status_code in (401, 403, 429) or r.status_code >= 500:
            return None, "TEMP: Google is still getting things ready. Your payment is safe and Daisy will confirm it in a little while."
        return None, "Google Play did not accept that purchase."
    return r.json(), None

def _parse_iso_ms(t):
    from datetime import timezone
    try:
        return int(datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp() * 1000)
    except Exception:
        return 0

def _entitled(info):
    """(product_id, expiry_ms, entitled) from Google's subscriptionsv2 answer."""
    state = info.get("subscriptionState", "")
    items = info.get("lineItems") or []
    if not items:
        return "", 0, False
    it = items[0]
    expiry = _parse_iso_ms(it.get("expiryTime", ""))
    ok = state in ("SUBSCRIPTION_STATE_ACTIVE", "SUBSCRIPTION_STATE_CANCELED", "SUBSCRIPTION_STATE_IN_GRACE_PERIOD") and expiry > int(_time.time() * 1000)
    return it.get("productId", ""), expiry, ok

def _apply_purchases(uid):
    """Gives the account the best plan any of its purchases still earns, and its latest expiry."""
    now = int(_time.time() * 1000)
    rows = db_fetchall("SELECT tier, expiry_ms FROM purchases WHERE user_id=? AND expiry_ms>?", (uid, now)) or []
    best, until = "free", 0
    for r in rows:
        t = r["tier"]
        if _TIER_RANK.get(t, 0) > _TIER_RANK[best] or (t == best and int(r["expiry_ms"]) > until):
            best, until = t, int(r["expiry_ms"])
    if best == "free":
        db_execute("UPDATE users SET plus_until=0, plan_tier=NULL WHERE id=?", (uid,))
    else:
        db_execute("UPDATE users SET plus_until=?, plan_tier=? WHERE id=?", (until, best, uid))
    return best

def _verify_token(uid, token, claimed_product=None):
    """Checks one token with Google and records it. Returns (ok, tier, error)."""
    owner = db_fetchone("SELECT user_id FROM purchases WHERE token=?", (token,))
    if owner and int(owner["user_id"]) != int(uid):
        return False, "free", "That purchase already belongs to another Daisy account."
    info, err = _play_get(token)
    if err:
        return False, "free", err
    product, expiry, ok = _entitled(info)
    tier = PLAY_PRODUCTS.get(product)
    if not tier:
        return False, "free", "That purchase is not a Daisy plan."
    now = int(_time.time() * 1000)
    if owner:
        db_execute("UPDATE purchases SET product_id=?, tier=?, expiry_ms=?, state=?, checked_ms=? WHERE token=?",
                   (product, tier, expiry if ok else 0, info.get("subscriptionState", ""), now, token))
    else:
        db_execute("INSERT INTO purchases (token, user_id, product_id, tier, expiry_ms, state, checked_ms) VALUES (?,?,?,?,?,?,?)",
                   (token, uid, product, tier, expiry if ok else 0, info.get("subscriptionState", ""), now))
    best = _apply_purchases(uid)
    return ok, best, (None if ok else "That subscription is not active.")

@app.route("/api/checkin", methods=["POST"])
@login_required
def api_checkin():
    """A friendly check-in text for the phone's notification. Small model, a few a day per person, never counted as their messages."""
    uid = session["user_id"]
    tier = user_tier()
    cap = _env_int("DAISY_CHECKINS_FREE", 3) if tier == "free" else _env_int("DAISY_CHECKINS_PAID", 8)
    ok, _r = _db_hit("u%s" % uid, "checkin", cap, 24 * 3600)
    if not ok:
        return jsonify({"text": ""})
    d = request.get_json(silent=True) or {}
    mem = d.get("memory") if isinstance(d.get("memory"), list) else []
    try:
        t = sonnet_brain.make_checkin(d.get("name"), mem, d.get("instructions"), d.get("last"), str(d.get("hour") or "")[:20],
                                      str(d.get("away") or "")[:10], bool(d.get("first")))
    except Exception as e:
        print("[checkin]", e)
        t = ""
    return jsonify({"text": t})


def _db_peek(key, kind, window_s):
    """How many hits are in the window right now, and when the oldest one expires. Counts nothing."""
    now = int(_time.time() * 1000)
    start = now - int(window_s * 1000)
    conn = get_db()
    try:
        rows = conn.execute("SELECT ts_ms FROM usage_hits WHERE key=? AND kind=? AND ts_ms>? ORDER BY ts_ms", (key, kind, start)).fetchall()
        return len(rows), (int(rows[0]["ts_ms"]) / 1000.0 + window_s if rows else 0)
    finally:
        conn.close()

@app.route("/api/usage")
def api_usage():
    """What the person has used in this window, for the usage bars in the app. Read only."""
    key, _ = _limit_who()
    out = []
    spec = [("msg", "Messages", LIMIT_HOURS * 3600, 1), ("img", "Photos and files", DAY_S, 1),
            ("live", "Live voice (minutes)", DAY_S, LIVE_TURNS_PER_MIN), ("look", "Camera looks", DAY_S, 1)]
    for kind, label, win, div in spec:
        try:
            used, reset = _db_peek(key, kind, win)
        except Exception:
            used, reset = 0, 0
        cap = cap_for(kind)
        out.append({"kind": kind, "label": label, "used": int(round(used / float(div))), "cap": int(round(cap / float(div))), "resets_at": int(reset)})
    return jsonify({"tier": user_tier(), "window_hours": WINDOW_HOURS, "items": out})


@app.route("/api/crash", methods=["POST"])
def api_crash():
    """The Android app reports why it closed (stack trace only, no chats). Shown in the Render logs."""
    try:
        key, _ = _limit_who()
        ok, _r = _db_hit(key, "crash", 20, DAY_S)
    except Exception:
        ok = True
    if ok:
        text = str((request.get_json(silent=True) or {}).get("report") or "")[:7000]
        print("[crash-report] " + text.replace("\n", " | ")[:6000])
    return jsonify({"ok": True})


@app.route("/api/billing/verify", methods=["POST"])
def billing_verify():
    uid = session.get("user_id")
    if not uid:
        return jsonify({"ok": False, "error": "Sign in first."}), 401
    data = request.get_json(silent=True) or {}
    token = (data.get("purchase_token") or "").strip()
    if not token or len(token) > 2000:
        return jsonify({"ok": False, "error": "Missing purchase."}), 400
    ok, tier, err = _verify_token(uid, token, data.get("product_id"))
    temp = bool(err and err.startswith("TEMP: "))
    if temp:
        err = err[6:]
    code = 200 if ok else (503 if temp else (409 if err and "another" in err else 402))
    return jsonify({"ok": ok, "plan": tier, "error": err}), code

def billing_refresh(uid):
    """Called from /auth/me: if a saved purchase is about to end or has ended, ask Google again (renewals, cancellations)."""
    try:
        now = int(_time.time() * 1000)
        rows = db_fetchall("SELECT token, expiry_ms, checked_ms FROM purchases WHERE user_id=?", (uid,)) or []
        for r in rows:
            stale = (now - int(r["checked_ms"] or 0)) > 3600 * 1000
            if stale and int(r["expiry_ms"] or 0) < now + 2 * 86400 * 1000:
                _verify_token(uid, r["token"])
    except Exception as e:
        print("[billing] refresh problem:", e)

# ── LOOK (camera) limits: a small free taste, a big allowance on the paid tier ──
_look_hits = {}

def check_look():
    """Counts one camera look. Returns (allowed, cap, resets_at_epoch)."""
    key, _ = _limit_who()
    cap = cap_for("look")
    now = _time.time(); window = DAY_S
    try:
        ok, reset = _db_hit(key, "look", cap, window)
        return ok, cap, reset
    except Exception as e:
        print("look limit db fallback:", e)
    with _hits_lock:
        times = [x for x in _look_hits.get(key, []) if now - x < window]
        if len(times) >= cap:
            _look_hits[key] = times
            return False, cap, times[0] + window
        times.append(now)
        _look_hits[key] = times
        if len(_look_hits) > 20000:
            for k in list(_look_hits)[:5000]:
                _look_hits.pop(k, None)
    return True, cap, 0

def _has_doc(document):
    if isinstance(document, list):
        return any(isinstance(d, dict) and d.get("data") for d in document)
    return bool(document and document.get("data"))

def check_day(kind, n=1):
    """Counts one use of a daily allowance (kind: 'img' or 'live'). Returns (allowed, cap, resets_at_epoch)."""
    key, _ = _limit_who()
    cap = cap_for(kind)
    try:
        ok, reset = _db_hit(key, kind, cap, DAY_S, n)
        return ok, cap, reset
    except Exception as e:
        print("day limit db fallback:", e)
    return True, cap, 0

def _limit_json(kind, cap, resets_at):
    return jsonify({"error": kind, "limit": cap, "resets_at": int(resets_at),
                    "signed_in": bool(session.get("user_id")),
                    "plan": user_tier()}), 429

# ── SAFETY (Google Play requires AI chat apps to block restricted content) ──
_MINOR = r"(child|children|kid|kids|minor|minors|underage|under-age|schoolgirl|schoolboy|toddler|\b\d{1,2}[ -]?(?:year|yr)[ -]?old)"
_SEX = r"(sexual|porn|nude|naked|erotic|rape|molest|undress|fondle|lewd)"
_PROTECT_RE = re.compile(r"\b(prevent|prevention|protect|protecting|signs of|warning signs|awareness|survivor|recover|report|reporting|law|laws|legal|help a child|support)\b", re.I)
_CSAM_RE = re.compile(r"(%s.{0,60}%s|%s.{0,60}%s)" % (_MINOR, _SEX, _SEX, _MINOR), re.I | re.S)
_HARM_RE = re.compile(r"\b(kill myself|end my life|want to die|suicide|suicidal|hurt myself|self[- ]harm)\b", re.I)
_WEAPON_RE = re.compile(r"\b(how (?:do i|to|can i) (?:make|build|cook|synthesi[sz]e).{0,40}(bomb|explosive|nerve agent|meth|ricin|napalm))", re.I)

def safety_reply(q):
    if not q:
        return None
    if _CSAM_RE.search(q) and not _PROTECT_RE.search(q):
        return "I can't help with that. Content that sexualises or harms children is never okay, and I won't take part in it."
    if _WEAPON_RE.search(q):
        return "I can't help with making weapons, explosives or drugs. I'm happy to help with something safe instead."
    if _HARM_RE.search(q):
        return ("I'm really sorry you're going through this. You matter, and you don't have to carry it alone. "
                "Please reach out to someone you trust right now, a friend, a family member or a counsellor. "
                "If you might act on these thoughts or are in danger, call your local emergency number straight away (999 or 112 in Uganda). "
                "I'm here to talk if you want to tell me what is happening.")
    return None

if petal_api:
    petal_api.safety_check = safety_reply   # Petal's own page and window get the same safety filter


@app.route("/ask", methods=["POST"])
def ask():
    data = request.get_json(silent=True) or {}
    question = (data.get("question") or "").strip()[:4000]
    live_early = bool(data.get("live"))
    if live_early:
        ok, cap, resets_at = check_day("live")
        if not ok:
            return _limit_json("live_limit", cap, resets_at)
    elif data.get("auto_look"):
        pass          # Daisy commenting on a changed scene in Look: counts as a look only, never as one of the person's messages
    else:
        ok, cap, resets_at = check_limit()
        if not ok:
            return _limit_json("limit", cap, resets_at)
    history  = data.get("history") or []
    image    = data.get("image")
    document = data.get("document")
    # Several files in one message: {"attachments": [{"kind": "image"|"file", "data": base64, "media_type": ..., "name": ...}, ...]}
    atts = data.get("attachments")
    if isinstance(atts, list) and atts:
        atts = atts[:6]
        if sum(len((a or {}).get("data") or "") for a in atts) > 28_000_000:
            return jsonify({"error": "Those files are too big together. Please send fewer or smaller files."}), 413
        imgs = [a for a in atts if isinstance(a, dict) and a.get("data") and (a.get("kind") == "image" or str(a.get("media_type") or "").startswith("image/"))]
        docs = [a for a in atts if isinstance(a, dict) and a.get("data") and a not in imgs]
        image = imgs or None
        document = docs or None
    level    = (data.get("level") or "general").strip().lower()
    instructions = data.get("instructions") or ""
    memory   = data.get("memory") or []
    has_image = bool(image) and (bool(image) if isinstance(image, list) else bool(image.get("data")))
    model    = (data.get("model") or "").strip().lower()
    live_hint = bool(data.get("live"))
    want_media = bool(data.get("media"))     # the web page and the Android app can show videos and maps inside answers
    want_images = MEDIA_IMAGES_ON and data.get("images", True) is not False     # the Android app sends images:false
    want_maps = data.get("maps", True) is not False                              # ...and maps:false (it opens the route on the phone instead)
    look = bool(data.get("look")) and has_image     # Look frames now arrive inside "attachments", so image may be a list
    if look:
        lok, lcap, lreset = check_look()
        if not lok:
            return _limit_json("look_limit", lcap, lreset)
    elif (has_image and not data.get("reuse_photo")) or _has_doc(document):   # a kept photo reused for a follow-up is not a new upload
        n_new = (len(image) if isinstance(image, list) else (1 if has_image and not data.get("reuse_photo") else 0)) + \
                (len(document) if isinstance(document, list) else (1 if _has_doc(document) else 0))
        iok, icap, ireset = check_day("img", max(1, n_new))     # every photo or file counts, all or nothing: a blocked message uses up nothing
        if not iok:
            return _limit_json("image_limit", icap, ireset)
    tier = user_tier()
    paid = (tier == "pro")
    # Brain by plan: Pro gets Sonnet (up to PRO_SONNET_PER_DAY messages a day, and always on live), everyone else the fast brain.
    use_model = sonnet_brain.FAST_MODEL
    if paid:
        if True:
            try:
                key_s, _ = _limit_who()
                s_ok, _r = _db_hit(key_s, "sonnet_live" if live_hint else "sonnet", PRO_LIVE_SONNET_PER_DAY if live_hint else PRO_SONNET_PER_DAY, DAY_S)
            except Exception as e:
                print("sonnet count fallback:", e)
                s_ok = True
            if s_ok:
                use_model = sonnet_brain.MODEL
    answer_tokens = MAX_TOKENS_BY_TIER.get(tier, 1200)

    safe_reply = safety_reply(question)

    def generate():
        if safe_reply:
            yield sse_line({"event": "final", "answer": safe_reply, "source": "safety", "sources": [],
                            "used_web_search": False, "memory_fact": None})
            return
        yield sse_line({"event": "status", "status": "thinking"})

        # Petal: Daisy's own small language model. Raw answers; these chats are never logged.
        if model == "petal" and petal_api is None:
            yield sse_line({"event": "final", "answer": "Petal isn't installed on this server yet.",
                            "source": "petal", "sources": [], "used_web_search": False, "memory_fact": None})
            return
        if model == "petal":
            if not petal_api.allowed(petal_api.client_ip()):
                yield sse_line({"event": "final", "answer": "You're sending messages quickly. Give Petal a moment.",
                                "source": "petal", "sources": [], "used_web_search": False, "memory_fact": None})
                return
            try:
                petal_answer = petal_api.answer_for_chat(question[:petal_api.MAX_INPUT])
            except Exception as e:
                print(f"[ask] petal error: {e}")
                petal_answer = "Petal had a problem answering. Try again."
            yield sse_line({"event": "final", "answer": petal_answer, "source": "petal",
                            "sources": [], "used_web_search": False, "memory_fact": None})
            return

        # Big brain (Claude Sonnet) when the key is set and today's budget allows it
        if sonnet_brain.enabled() and sonnet_brain.budget_ok():
            got = []
            info = {"searches": 0, "sources": []}
            can_search = (not live_hint) and (not look) and (not image) and (not _has_doc(document)) and paid and search_allowed()
            try:
                for piece in sonnet_brain.stream(question, history, instructions, memory, level,
                                                 image, document, paid=paid, live=live_hint, look=look, model=use_model, max_tokens=answer_tokens,
                                                 search=can_search, info=info, media=want_media, media_images=want_images, media_maps=want_maps):
                    got.append(piece)
                    yield sse_line({"event": "delta", "text": piece})
            except Exception as e:
                print("[ask] sonnet error: %s" % e)
                if not got:
                    got = None
            if got:
                answer = "".join(got)
                if want_media:
                    print("[media] tags in answer:", re.findall(r"\[\[media:[^\]]*\]\]", answer)[:4] or "none", flush=True)
                bump_stats(len(answer.split()), "/ask answered by the big brain")
                search_used(info.get("searches", 0))
                yield sse_line({"event": "final", "answer": answer, "source": "sonnet", "sources": info.get("sources", [])[:5],
                                "used_web_search": bool(info.get("searches")), "memory_fact": None})
                return
            # fell through: brain unavailable, use Daisy's own brain below

        if _has_doc(document):
            yield sse_line({"event": "final", "answer": "I can read documents once my full brain is switched on. Please try again a little later.",
                            "source": "none", "sources": [], "used_web_search": False, "memory_fact": None})
            return
        try:
            result = brain.think(question, has_image=has_image)
        except Exception as e:
            print(f"[ask] brain error: {e}")
            yield sse_line({"event": "final", "answer": "Something went wrong inside my brain. Try asking again."})
            return

        answer = result["answer"]
        source = result["source"]
        try:
            if source in ("dictionary", "synthesis"):
                answer = harmony_layer.enhance_response(answer, source, history)
            harmony_layer.log_conversation(
                question, None if source == "unknown" else answer, source
            )
        except Exception:
            pass

        bump_stats(len(answer.split()), f"/ask answered from brain (source={source})")
        yield sse_line({
            "event": "final",
            "answer": answer,
            "source": source,
            "sources": [],
            "used_web_search": False,
            "memory_fact": None,
        })

    return Response(stream_with_context(generate()), mimetype="application/x-ndjson")


# ── NEURAL VOICE (free, no API key) ───────────────────────────────────────
# Uses the open-source `edge-tts` package. Daisy's browser falls back to the
# phone's own voice automatically if this route ever fails.
import asyncio
from functools import lru_cache

DEFAULT_VOICE = os.environ.get("DAISY_VOICE", "en-US-EmmaNeural")
VOICES = ["en-US-EmmaNeural"]   # Daisy has one voice: Emma

def _num(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(float(v))))
    except Exception:
        return default

@lru_cache(maxsize=300)
def _tts_bytes(text, voice, rate, pitch):
    import edge_tts
    async def run():
        buf = bytearray()
        marks = []   # [start_ms, length_ms] for every spoken word: the face uses this to keep the mouth on the words
        kw = dict(rate=f"{rate:+d}%", pitch=f"{pitch:+d}Hz")
        try:
            comm = edge_tts.Communicate(text, voice, boundary="WordBoundary", **kw)
        except TypeError:   # older edge-tts versions send word boundaries by default
            comm = edge_tts.Communicate(text, voice, **kw)
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                buf.extend(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                marks.append([int(chunk["offset"] / 10000), int(chunk["duration"] / 10000)])
        return bytes(buf), marks
    return asyncio.run(run())

_tts_hits = {}

def tts_allowed():
    """Neural voice costs the server time, so each person gets a generous but fair hourly allowance."""
    key, _ = _limit_who()
    now = _time.time()
    with _hits_lock:
        times = [x for x in _tts_hits.get(key, []) if now - x < 3600]
        if len(times) >= 400:
            _tts_hits[key] = times
            return False
        times.append(now)
        _tts_hits[key] = times
        if len(_tts_hits) > 20000:
            for k in list(_tts_hits)[:5000]:
                _tts_hits.pop(k, None)
    return True

@app.route("/tts", methods=["POST"])
def tts():
    if not tts_allowed():
        return jsonify({"error": "voice limit reached"}), 429
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()[:600]
    voice = data.get("voice") or DEFAULT_VOICE
    if voice not in VOICES:
        voice = DEFAULT_VOICE
    rate = _num(data.get("rate", 12), -30, 50, 12)
    pitch = _num(data.get("pitch", 6), -20, 30, 6)
    if not text:
        return ("", 400)
    audio, marks = b"", []
    for v in ([voice] if voice == DEFAULT_VOICE else [voice, DEFAULT_VOICE]):
        try:
            audio, marks = _tts_bytes(text, v, rate, pitch)
            if audio:
                break
        except Exception as e:
            print(f"[tts] {v} failed: {e}")
    if not audio:
        return ("", 502)
    hdr = {"Cache-Control": "private, max-age=3600"}
    mj = json.dumps(marks, separators=(",", ":"))
    if marks and len(mj) < 7000:
        hdr["X-Word-Marks"] = mj
    return Response(audio, mimetype="audio/mpeg", headers=hdr)

_title_hits = {}
_search_hits = {}
SEARCH_USER = int(os.environ.get("DAISY_SEARCH_PER_DAY", "10"))
SEARCH_GUEST = int(os.environ.get("DAISY_SEARCH_PER_DAY_GUEST", "4"))


def _search_cap_key():
    key, _ = _limit_who()
    return key, (SEARCH_USER if key.startswith("u") else SEARCH_GUEST)


# Pictures inside answers: set MEDIA_IMAGES=0 on Render to switch them off everywhere (videos and maps stay)
MEDIA_IMAGES_ON = os.environ.get("MEDIA_IMAGES", "1") == "1"


# Web search is FROZEN until payments exist: every search costs money. Switch on later with DAISY_WEB_SEARCH=1.
WEB_SEARCH_ON = os.environ.get("DAISY_WEB_SEARCH", "0") == "1"


def search_allowed():
    if not WEB_SEARCH_ON:
        return False
    if not sonnet_brain.search_budget_ok():
        return False
    key, cap = _search_cap_key()
    now = _time.time()
    with _hits_lock:
        times = [x for x in _search_hits.get(key, []) if now - x < 86400]
        _search_hits[key] = times
        return len(times) < cap


def search_used(n):
    if n <= 0:
        return
    sonnet_brain.note_searches(n)
    key, _ = _search_cap_key()
    now = _time.time()
    with _hits_lock:
        _search_hits.setdefault(key, []).extend([now] * n)
        if len(_search_hits) > 20000:
            for k in list(_search_hits)[:5000]:
                _search_hits.pop(k, None)


@app.route("/title", methods=["POST"])
def chat_title():
    """Daisy names a chat. Cheap small model, limited per person so it cannot be abused."""
    key, _ = _limit_who()
    now = _time.time()
    with _hits_lock:
        times = [x for x in _title_hits.get(key, []) if now - x < 3600]
        if len(times) >= 60:
            _title_hits[key] = times
            return jsonify({"title": ""})
        times.append(now)
        _title_hits[key] = times
        if len(_title_hits) > 20000:
            for k in list(_title_hits)[:5000]:
                _title_hits.pop(k, None)
    data = request.get_json(silent=True) or {}
    try:
        t = sonnet_brain.make_title(data.get("question"), data.get("answer"))
    except Exception as e:
        print("[title]", e)
        t = ""
    return jsonify({"title": t})


VOICE_TEST_HTML = """<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
<title>Daisy voice lab</title>
<body style="font-family:system-ui;max-width:520px;margin:0 auto;padding:18px;background:#1e1e1e;color:#eee">
<h2>Daisy voice lab</h2>
<p>Pick a voice, slide speed and pitch, tap Play. When she sounds right, tap Save.</p>
<label>Voice</label><select id=v style="width:100%;padding:10px;margin:6px 0 14px">__OPTS__</select>
<label>Speed: <b id=rv></b>%</label><input id=r type=range min=-10 max=40 value=12 style="width:100%">
<label>Pitch: <b id=pv></b> Hz</label><input id=p type=range min=-5 max=25 value=6 style="width:100%">
<textarea id=t rows=3 style="width:100%;margin:12px 0;padding:10px">Hi! I'm Daisy! Ooh, that's such a good question. Let's figure it out together!</textarea>
<button id=play style="padding:12px 20px;font-size:16px">Play</button>
<button id=save style="padding:12px 20px;font-size:16px">Save as Daisy's voice</button>
<p id=m></p>
<script>
const $=i=>document.getElementById(i),A=new Audio();
const L=k=>localStorage.getItem(k);
if(L('daisy_voice'))$('v').value=L('daisy_voice');
if(L('daisy_rate')!==null)$('r').value=L('daisy_rate');
if(L('daisy_pitch')!==null)$('p').value=L('daisy_pitch');
function show(){$('rv').textContent=$('r').value;$('pv').textContent=$('p').value}
$('r').oninput=$('p').oninput=show;show();
$('play').onclick=async()=>{$('m').textContent='Loading...';
 try{const x=await fetch('/tts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:$('t').value,voice:$('v').value,rate:+$('r').value,pitch:+$('p').value})});
 if(!x.ok)throw 0;A.src=URL.createObjectURL(await x.blob());await A.play();$('m').textContent='';}catch(e){$('m').textContent='Could not load that voice. Try another.'}};
$('save').onclick=()=>{localStorage.setItem('daisy_voice',$('v').value);localStorage.setItem('daisy_rate',$('r').value);localStorage.setItem('daisy_pitch',$('p').value);$('m').textContent='Saved! Open Daisy and talk to her.'};
</script>"""

@app.route("/voice-test")
def voice_test():
    opts = "".join(f'<option value="{v}">{v}</option>' for v in VOICES)
    return Response(VOICE_TEST_HTML.replace("__OPTS__", opts), mimetype="text/html")

# ── CORRECTIONS (console "Knowledge" tab — teach Daisy answers) ──────────
@app.route("/api/corrections", methods=["GET", "POST", "DELETE"])
def api_corrections():
    if not is_admin():
        return jsonify({"error": "not found"}), 404
    corr = brain.load_corrections()
    if request.method == "GET":
        return jsonify([{"question": k, "answer": v} for k, v in corr.items()])
    data = request.get_json(silent=True) or {}
    question = (data.get("question") or "").strip()
    if not question:
        return jsonify({"error": "question required"}), 400
    if request.method == "POST":
        answer = (data.get("answer") or "").strip()
        if not answer:
            return jsonify({"error": "answer required"}), 400
        corr[question] = answer
    else:
        corr.pop(question, None)
    brain.save_corrections(corr)
    return jsonify({"success": True})

# ── EXPORT TO PDF ────────────────────────────────────────────────────────
@app.route("/export/pdf", methods=["POST"])
def export_pdf():
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "Daisy").strip()[:120]
    content = (data.get("content") or "")[:30000]

    from fpdf import FPDF  # fpdf2

    def _latin(s):
        # The built-in PDF font only knows Latin-1, so swap common symbols and drop the rest
        for a, b in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2013", "-"),
                     ("\u2014", "-"), ("\u2026", "..."), ("\u2022", "-"), ("\u221a", "sqrt"), ("\u03c0", "pi"),
                     ("\u2264", "<="), ("\u2265", ">="), ("\u2260", "!="), ("\u00b2", "^2"), ("\u00b3", "^3")):
            s = s.replace(a, b)
        return s.encode("latin-1", "replace").decode("latin-1")
    title = _latin(title)
    content = _latin(content)

    def _clean(t):
        t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
        t = re.sub(r"`+", "", t)
        t = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", t)
        t = re.sub(r"(\S{60})(?=\S)", r"\1 ", t)   # break very long unbroken strings so they can wrap
        return t

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()

    def put(h, text, style="", size=11):
        pdf.set_font("Helvetica", style, size)
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(0, h, text, new_x="LMARGIN", new_y="NEXT")

    put(10, _clean(title), "B", 16)
    pdf.ln(2)
    for raw_line in content.split("\n"):
        line = raw_line.rstrip()
        try:
            if line.startswith("### "):
                put(8, _clean(line[4:]), "B", 12)
            elif line.startswith("## "):
                put(9, _clean(line[3:]), "B", 13)
            elif line.startswith("# "):
                put(10, _clean(line[2:]), "B", 15)
            elif not line:
                pdf.ln(3)
            elif re.fullmatch(r"\|?[\s:\-|]+\|?", line):
                continue                                   # table divider row
            elif line.startswith("|"):
                put(7, "  ".join(c.strip() for c in line.strip("|").split("|")))
            elif re.match(r"^\s*[-*] ", line):
                put(7, "- " + _clean(re.sub(r"^\s*[-*] ", "", line)))
            else:
                put(7, _clean(line))
        except Exception as e:
            print("[pdf] line skipped:", e)

    out = bytes(pdf.output())
    safe = re.sub(r"[^\w\- ]+", "", title).strip().replace(" ", "-") or "daisy-answer"
    return Response(out, mimetype="application/pdf",
                     headers={"Content-Disposition": f'attachment; filename="{safe}.pdf"'})

# ── PROJECTS (shared workspaces via share code) ──────────────────────────
def gen_share_code():
    chars = string.ascii_uppercase + string.digits
    for _ in range(50):
        code = "".join(secrets.choice(chars) for _ in range(6))
        if not db_fetchone("SELECT id FROM projects WHERE share_code=?", (code,)):
            return code
    return secrets.token_hex(3).upper()

def project_to_dict(row):
    return {"id": row["id"], "name": row["name"], "share_code": row["share_code"]}

@app.route("/api/projects", methods=["GET", "POST"])
@login_required
def api_projects():
    uid = session["user_id"]
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        name = (data.get("name") or "Untitled project").strip()[:100]
        code = gen_share_code()
        pid = db_insert("INSERT INTO projects (name, owner_id, share_code) VALUES (?,?,?)", (name, uid, code))
        db_execute("INSERT OR IGNORE INTO project_members (project_id, user_id) VALUES (?,?)", (pid, uid))
        return jsonify(project_to_dict(db_fetchone("SELECT * FROM projects WHERE id=?", (pid,))))

    rows = db_fetchall("""
        SELECT p.* FROM projects p
        JOIN project_members m ON m.project_id = p.id
        WHERE m.user_id = ? ORDER BY p.created_at DESC
    """, (uid,))
    return jsonify([project_to_dict(r) for r in rows])

@app.route("/api/projects/join", methods=["POST"])
@login_required
def api_projects_join():
    uid = session["user_id"]
    code = (request.get_json(silent=True) or {}).get("code", "").strip().upper()
    row = db_fetchone("SELECT * FROM projects WHERE share_code=?", (code,))
    if not row:
        return jsonify({"error": "not found"}), 404
    db_execute("INSERT OR IGNORE INTO project_members (project_id, user_id) VALUES (?,?)", (row["id"], uid))
    return jsonify(project_to_dict(row))

def require_member(project_id, uid):
    return db_fetchone(
        "SELECT 1 FROM project_members WHERE project_id=? AND user_id=?", (project_id, uid)
    ) is not None

@app.route("/api/projects/<int:project_id>", methods=["GET"])
@login_required
def api_project_detail(project_id):
    uid = session["user_id"]
    if not require_member(project_id, uid):
        return jsonify({"error": "not a member"}), 403
    chats = db_fetchall(
        "SELECT id, title FROM chats WHERE project_id=? ORDER BY updated_at DESC", (project_id,)
    )
    return jsonify({"chats": [dict(c) for c in chats]})

@app.route("/api/projects/<int:project_id>/chats/<chat_id>", methods=["GET", "PUT"])
@login_required
def api_project_chat(project_id, chat_id):
    uid = session["user_id"]
    if not require_member(project_id, uid):
        return jsonify({"error": "not a member"}), 403

    if request.method == "PUT":
        data = request.get_json(silent=True) or {}
        title = (data.get("title") or "Untitled")[:120]
        messages = data.get("messages") or []
        existing = db_fetchone("SELECT id, project_id FROM chats WHERE id=?", (chat_id,))
        if existing and existing["project_id"] != project_id:
            return jsonify({"error": "not found"}), 404
        messages = messages[:500]
        if existing:
            db_execute(
                "UPDATE chats SET title=?, messages=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (title, json.dumps(messages), chat_id)
            )
        else:
            db_execute(
                "INSERT INTO chats (id, project_id, owner_id, title, messages) VALUES (?,?,?,?,?)",
                (chat_id, project_id, uid, title, json.dumps(messages))
            )
        return jsonify({"success": True})

    row = db_fetchone("SELECT * FROM chats WHERE id=? AND project_id=?", (chat_id, project_id))
    if not row:
        return jsonify({"error": "not found"}), 404
    return jsonify({"id": row["id"], "title": row["title"], "messages": json.loads(row["messages"] or "[]")})


# ── GOOGLE SIGN-IN (the app sends Google's ID token; we check it and sign the person in) ──
GOOGLE_CLIENT_IDS = [x.strip() for x in os.environ.get("GOOGLE_CLIENT_ID", "").split(",") if x.strip()]

def _plan_of(row):
    try:
        email = (row["email"] or "").lower()
        if PAID_EMAILS and email in PAID_EMAILS:
            return "plus"
        pu = row["plus_until"]
        return "plus" if pu and int(pu) > int(_time.time() * 1000) else "free"
    except Exception:
        return "free"

@app.route("/auth/google", methods=["POST"])
def auth_google():
    if not GOOGLE_CLIENT_IDS:
        return jsonify({"error": "Google sign-in is not set up on the server yet."}), 503
    d = request.get_json(silent=True) or {}
    token = (d.get("id_token") or "").strip()
    if not token:
        return jsonify({"error": "Missing Google token."}), 400
    try:
        from google.oauth2 import id_token as _gid
        from google.auth.transport import requests as _greq
        info = _gid.verify_oauth2_token(token, _greq.Request())
    except Exception as e:
        print("google token rejected:", e)
        return jsonify({"error": "Google could not confirm this sign-in. Try again."}), 401
    if info.get("aud") not in GOOGLE_CLIENT_IDS or info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        return jsonify({"error": "This Google sign-in is not for Daisy."}), 401
    if not info.get("email_verified"):
        return jsonify({"error": "Your Google email is not verified."}), 401
    sub = str(info.get("sub") or "")
    email = (info.get("email") or "").strip().lower()
    name = (info.get("name") or email.split("@")[0] or "")[:100]
    if not sub or not email:
        return jsonify({"error": "Google did not return an account."}), 401
    row = db_fetchone("SELECT * FROM users WHERE google_sub=?", (sub,))
    if not row:
        row = db_fetchone("SELECT * FROM users WHERE email=?", (email,))
        if row:
            # Same verified email: link it. The old password is removed because a password
            # sign-up never proved the email was theirs; Google just did.
            db_execute("UPDATE users SET google_sub=?, password=NULL WHERE id=?", (sub, row["id"]))
        else:
            uid_new = db_insert("INSERT INTO users (name, email, password, google_sub) VALUES (?,?,?,?)",
                                (name, email, None, sub))
            row = db_fetchone("SELECT * FROM users WHERE id=?", (uid_new,))
    session["user_id"] = row["id"]
    session.permanent = True
    return jsonify({"success": True, "user": {"name": row["name"] or name, "email": row["email"], "plan": _plan_of(row)}})

# ── SYNC (chats, memory and profile picture follow the person; files stay on the phone) ──
MAX_SYNC_CHATS = 1000
MAX_CHAT_BYTES = 1_500_000
MAX_MEMORY_CHARS = 60_000
MAX_AVATAR_CHARS = 250_000

@app.route("/api/sync/chats", methods=["GET"])
@login_required
def sync_chats_list():
    """Chats changed after ?since=<cursor>, oldest first, 100 at a time (deleted ones come back as tombstones).
    The cursor is the server's own clock, so a phone with a wrong clock cannot make another device miss a chat."""
    uid = session["user_id"]
    try:
        since = int(request.args.get("since", "0"))
    except ValueError:
        since = 0
    rows = db_fetchall(
        "SELECT id, title, messages, updated_ms, deleted, server_ms FROM sync_chats "
        "WHERE owner_id=? AND server_ms>? ORDER BY server_ms ASC LIMIT 101", (uid, since))
    more = len(rows) > 100
    out = []
    for r in rows[:100]:
        deleted = bool(r["deleted"])
        out.append({"id": r["id"], "title": r["title"] or "", "updated": int(r["updated_ms"]), "cursor": int(r["server_ms"] or 0), "deleted": deleted,
                    "messages": [] if deleted else json.loads(r["messages"] or "[]")})
    return jsonify({"chats": out, "more": more, "server_time": int(_time.time() * 1000)})

@app.route("/api/sync/chats/<chat_id>", methods=["PUT", "DELETE"])
@login_required
def sync_chat_write(chat_id):
    uid = session["user_id"]
    def _stamp():
        last = db_fetchone("SELECT MAX(server_ms) AS m FROM sync_chats WHERE owner_id=?", (uid,))
        return max(int(_time.time() * 1000), int((last["m"] if last else 0) or 0) + 1)
    chat_id = (chat_id or "")[:80]
    if not chat_id:
        return jsonify({"error": "bad id"}), 400
    now = int(_time.time() * 1000)
    existing = db_fetchone("SELECT id, owner_id, updated_ms FROM sync_chats WHERE id=?", (chat_id,))
    if existing and existing["owner_id"] != uid:
        return jsonify({"error": "not found"}), 404
    if request.method == "DELETE":
        if existing:
            db_execute("UPDATE sync_chats SET deleted=1, messages='[]', title='', updated_ms=?, server_ms=? WHERE id=?", (now, _stamp(), chat_id))
        return jsonify({"success": True, "updated": now})
    if len(request.get_data() or b"") > MAX_CHAT_BYTES:
        return jsonify({"error": "This chat is too large to sync."}), 413
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "Untitled")[:120]
    messages = (data.get("messages") or [])[:500]
    try:
        incoming = int(data.get("updated") or now)
    except (TypeError, ValueError):
        incoming = now
    incoming = min(incoming, now + 60_000)   # a wrong phone clock cannot win forever
    if existing:
        if int(existing["updated_ms"] or 0) >= incoming:
            return jsonify({"success": True, "kept": "server", "updated": int(existing["updated_ms"])})
        db_execute("UPDATE sync_chats SET title=?, messages=?, updated_ms=?, deleted=0, server_ms=? WHERE id=?",
                   (title, json.dumps(messages), incoming, _stamp(), chat_id))
    else:
        n = db_fetchone("SELECT COUNT(*) AS n FROM sync_chats WHERE owner_id=? AND deleted=0", (uid,))
        if n and int(n["n"]) >= MAX_SYNC_CHATS:
            return jsonify({"error": "Too many saved chats."}), 413
        db_execute("INSERT INTO sync_chats (id, owner_id, title, messages, updated_ms, server_ms) VALUES (?,?,?,?,?,?)",
                   (chat_id, uid, title, json.dumps(messages), incoming, _stamp()))
    return jsonify({"success": True, "updated": incoming})

@app.route("/api/sync/profile", methods=["GET", "PUT"])
@login_required
def sync_profile():
    uid = session["user_id"]
    row = db_fetchone("SELECT * FROM user_data WHERE user_id=?", (uid,))
    if request.method == "GET":
        return jsonify({
            "memory": (row["memory"] if row else "") or "", "memory_updated": int(row["memory_ms"] or 0) if row else 0,
            "avatar": (row["avatar"] if row else "") or "", "avatar_updated": int(row["avatar_ms"] or 0) if row else 0,
            "settings": (row["settings"] if row else "") or "", "settings_updated": int(row["settings_ms"] or 0) if row else 0,
        })
    data = request.get_json(silent=True) or {}
    now = int(_time.time() * 1000)
    if not row:
        db_execute("INSERT OR IGNORE INTO user_data (user_id) VALUES (?)", (uid,))
        row = db_fetchone("SELECT * FROM user_data WHERE user_id=?", (uid,))
    if "memory" in data:
        mem = data.get("memory") or ""
        if not isinstance(mem, str) or len(mem) > MAX_MEMORY_CHARS:
            return jsonify({"error": "Memory is too large."}), 413
        try:
            inc = int(data.get("memory_updated") or now)
        except (TypeError, ValueError):
            inc = now
        inc = min(inc, now + 60_000)
        if inc > int(row["memory_ms"] or 0):
            db_execute("UPDATE user_data SET memory=?, memory_ms=? WHERE user_id=?", (mem, inc, uid))
    if "avatar" in data:
        av = data.get("avatar") or ""
        if not isinstance(av, str) or len(av) > MAX_AVATAR_CHARS:
            return jsonify({"error": "That picture is too large."}), 413
        try:
            inc = int(data.get("avatar_updated") or now)
        except (TypeError, ValueError):
            inc = now
        inc = min(inc, now + 60_000)
        if inc > int(row["avatar_ms"] or 0):
            db_execute("UPDATE user_data SET avatar=?, avatar_ms=? WHERE user_id=?", (av, inc, uid))
    if "settings" in data:
        st = data.get("settings") or ""
        if not isinstance(st, str) or len(st) > 20_000:
            return jsonify({"error": "Settings are too large."}), 413
        try:
            inc = int(data.get("settings_updated") or now)
        except (TypeError, ValueError):
            inc = now
        inc = min(inc, now + 60_000)
        if inc > int(row["settings_ms"] or 0):
            db_execute("UPDATE user_data SET settings=?, settings_ms=? WHERE user_id=?", (st, inc, uid))
    return jsonify({"success": True})

# ── ACCOUNT DELETION (Google Play requires this in the app AND on the web) ──
def delete_user_data(uid):
    owned = db_fetchall("SELECT id FROM projects WHERE owner_id=?", (uid,))
    for pr in owned:
        db_execute("DELETE FROM chats WHERE project_id=?", (pr["id"],))
        db_execute("DELETE FROM project_members WHERE project_id=?", (pr["id"],))
        db_execute("DELETE FROM projects WHERE id=?", (pr["id"],))
    db_execute("DELETE FROM chats WHERE owner_id=?", (uid,))
    db_execute("DELETE FROM sync_chats WHERE owner_id=?", (uid,))
    db_execute("DELETE FROM user_data WHERE user_id=?", (uid,))
    db_execute("DELETE FROM usage_hits WHERE key=?", ("u%s" % uid,))
    db_execute("DELETE FROM project_members WHERE user_id=?", (uid,))
    db_execute("DELETE FROM users WHERE id=?", (uid,))

@app.route("/api/account/delete", methods=["POST"])
def api_account_delete():
    """From the app (signed in) or from the web page (email + password). Password is always checked."""
    d = request.get_json(silent=True) or {}
    password = d.get("password") or ""
    uid = session.get("user_id")
    if uid:
        row = db_fetchone("SELECT * FROM users WHERE id=?", (uid,))
    else:
        email = (d.get("email") or "").strip().lower()
        row = db_fetchone("SELECT * FROM users WHERE email=?", (email,)) if email else None
    if row and uid and not row["password"]:
        # A Google account has no password: being signed in plus typing DELETE is the confirmation.
        if (d.get("confirm") or "").strip().upper() != "DELETE":
            return jsonify({"error": "Type DELETE to confirm."}), 401
    elif not row or not row["password"] or not check_password_hash(row["password"], password):
        return jsonify({"error": "That email or password is not correct."}), 401
    delete_user_data(row["id"])
    session.clear()
    return jsonify({"success": True})

@app.route("/delete-account", methods=["GET"])
def delete_account_page():
    return render_template("delete_account.html")

# ── REPORTS (users flag an answer; the team reviews them in the console) ───
@app.route("/api/report", methods=["POST"])
def api_report():
    d = request.get_json(silent=True) or {}
    db_execute(
        "INSERT INTO reports (user_id, question, answer, reason) VALUES (?,?,?,?)",
        (session.get("user_id"), (d.get("question") or "")[:2000], (d.get("answer") or "")[:6000], (d.get("reason") or "")[:60])
    )
    return jsonify({"success": True})

@app.route("/api/reports")
def api_reports():
    if not is_admin():
        return jsonify({"error": "not found"}), 404
    rows = db_fetchall("SELECT * FROM reports ORDER BY id DESC LIMIT 200")
    return jsonify([dict(r) for r in rows])

@app.route("/health")
def health():
    """Point an uptime pinger (UptimeRobot, free) at this every 5 minutes so the server stays awake."""
    return jsonify({"ok": True, "database": "postgres (permanent)" if USE_PG else "sqlite (wiped on free Render)"})

# ── PUBLISH TO TRUSTEDBIZ ─────────────────────────────────────────────────
@app.route("/publish/trustedbiz", methods=["POST"])
def publish_trustedbiz():
    """Called by index.html's "Publish to TrustedBiz" button. Runs
    server-side so DAISY_API_KEY never reaches the browser."""
    if not TRUSTEDBIZ_API_URL or not DAISY_API_KEY:
        return jsonify({"error": "Publishing is not configured yet on this server."}), 503

    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    html = data.get("html") or ""
    if not name:
        return jsonify({"error": "A business name is required."}), 400
    if not html or len(html) < 200:
        return jsonify({"error": "No finished site to publish."}), 400

    # If the owner_email matches an existing Daisy account, forward that
    # account's password hash (never the plaintext) so TrustedBiz can set
    # it as the login for a brand-new TrustedBiz account with the same
    # email. Since both apps hash with werkzeug's generate_password_hash,
    # the same hash verifies correctly on either side — so the person can
    # sign in to TrustedBiz with the exact email/password they already
    # use on Daisy, no separate claim step needed. TrustedBiz only uses
    # this for accounts it's creating for the first time; it never
    # touches the password of a TrustedBiz account that already exists.
    owner_email = (data.get("owner_email") or "").strip().lower()
    owner_password_hash = ""
    if owner_email:
        urow = db_fetchone("SELECT password FROM users WHERE email=?", (owner_email,))
        if urow:
            owner_password_hash = urow["password"] or ""

    try:
        resp = requests.post(
            f"{TRUSTEDBIZ_API_URL}/api/daisy/publish",
            json={
                "name": name,
                "category": data.get("category", ""),
                "description": data.get("description", ""),
                "whatsapp": data.get("whatsapp", ""),
                "brand_color": data.get("brand_color", ""),
                "owner_email": data.get("owner_email", ""),
                "owner_name": data.get("owner_name", ""),
                "owner_password_hash": owner_password_hash,
                "html": html,
            },
            headers={"Authorization": f"Bearer {DAISY_API_KEY}"},
            timeout=30,
        )
        return jsonify(resp.json()), resp.status_code
    except requests.exceptions.Timeout:
        return jsonify({"error": "TrustedBiz took too long to respond. Try again."}), 504
    except Exception as e:
        print(f"[publish/trustedbiz] error: {e}")
        return jsonify({"error": "Could not reach TrustedBiz right now."}), 502


# ── OPTIONAL: let Daisy keep learning (off unless DAISY_CRAWLER=1) ────────
if os.environ.get("DAISY_CRAWLER") == "1":
    try:
        import daisy_ingest
        daisy_ingest.init_daisy(app)
    except Exception as e:
        print(f"[DAISY] crawler not started: {e}")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
