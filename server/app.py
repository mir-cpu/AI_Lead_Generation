#!/usr/bin/env python3
"""Khadija admin auth server (Flask). Same protections as the stdlib version; data lives in Postgres.
Local dev:   python app.py create-admin you@example.com   then   python app.py
Production:  gunicorn app:app      (set DATABASE_URL, KHADIJA_SECURE_COOKIES=1, TRUST_PROXY=1)"""
import base64, getpass, hashlib, hmac, os, secrets, sqlite3, struct, sys, time
from flask import Flask, Response, g, jsonify, redirect, request, send_file
from werkzeug.middleware.proxy_fix import ProxyFix
import jobber_auth
import operations
import appointments
import dispatch
import portal
import admin_invites
from business import init_business, register
from landing_pages import (
    init_landing_pages,
    register_landing_pages
)
HERE = os.path.dirname(os.path.abspath(__file__))
# postgres://... in production; a local SQLite file when DATABASE_URL is not set
DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("KHADIJA_DB") or os.path.join(HERE, "auth.db")
DASH = os.environ.get("KHADIJA_DASH", os.path.join(HERE, "dashboard.html"))
SECURE = os.environ.get("KHADIJA_SECURE_COOKIES") == "1"
IDLE, ABSOLUTE = 30 * 60, 8 * 3600
MAX_FAILS, LOCK_SECS = 5, 15 * 60
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 4096                        # reject oversized bodies
if os.environ.get("TRUST_PROXY") == "1":                       # behind Render/Nginx: use the real client IP and scheme
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

# ---- Database layer: one tiny adapter so every query below works on SQLite and Postgres
class DB:
    def __init__(self, url):
        self.pg = url.startswith("postgres")
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row
            self.c = psycopg.connect(url, row_factory=dict_row)
        else:
            self.c = sqlite3.connect(url); self.c.row_factory = sqlite3.Row; self.c.execute("PRAGMA foreign_keys=ON")
    def run(self, sql, args=()): return self.c.execute(sql.replace("?", "%s") if self.pg else sql, args)
    def commit(self): self.c.commit()
    def close(self): self.c.close()

def init_db(db):
    pk = "SERIAL PRIMARY KEY" if db.pg else "INTEGER PRIMARY KEY"
    for s in (f"CREATE TABLE IF NOT EXISTS admins(id {pk}, email TEXT UNIQUE NOT NULL, pw TEXT NOT NULL, totp TEXT NOT NULL, "
              "fails INTEGER DEFAULT 0, locked_until DOUBLE PRECISION DEFAULT 0, last_step INTEGER DEFAULT 0)",
              "CREATE TABLE IF NOT EXISTS sessions(h TEXT PRIMARY KEY, admin_id INTEGER, created DOUBLE PRECISION, "
              "expires DOUBLE PRECISION, csrf TEXT)",
              "CREATE TABLE IF NOT EXISTS audit(ts DOUBLE PRECISION, email TEXT, event TEXT, ip TEXT)",
              "CREATE TABLE IF NOT EXISTS login_attempts(ip TEXT, ts DOUBLE PRECISION)"):
        db.run(s)
    db.commit()

def d():                                                        # one connection per request, always closed
    if "db" not in g: g.db = DB(DATABASE_URL)
    return g.db
@app.teardown_appcontext
def close_db(_):
    x = g.pop("db", None)
    if x: x.close()

with app.app_context():
    init_db(d())
    admin_invites.init(d())
    import applications, location_review
    applications.init(d())
    location_review.start()
    init_business(d())
    init_landing_pages(d())
    jobber_auth.init(d())
    operations.init(d())
    appointments.init(d())
    portal.init(d())
    dispatch.init(d())
    import acquisition
    acquisition.init(d())
    import marketplace_launch
    if d().pg and os.environ.get("RENDER_EXTERNAL_HOSTNAME")==marketplace_launch.HOST:
        marketplace_launch.publish(d())

def audit(db, email, event, ip):
    db.run("INSERT INTO audit VALUES(?,?,?,?)", (time.time(), email, event, ip)); db.commit()

# ---- Passwords (scrypt), TOTP, sessions: unchanged logic from the stdlib version
def _kdf(pw, salt): return hashlib.scrypt(pw.encode(), salt=salt, n=2**16, r=8, p=2, dklen=32, maxmem=2**27)
def hash_pw(pw):
    salt = os.urandom(16); return "scrypt$%s$%s" % (salt.hex(), _kdf(pw, salt).hex())
def check_pw(pw, stored):
    _, s, h = stored.split("$"); return hmac.compare_digest(_kdf(pw, bytes.fromhex(s)).hex(), h)
DUMMY = hash_pw("not-a-real-password")

def totp_at(secret, step):
    dg = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), "sha1").digest(); o = dg[-1] & 15
    return "%06d" % ((struct.unpack(">I", dg[o:o + 4])[0] & 0x7FFFFFFF) % 10**6)
def totp_ok(secret, code, last_step):
    now = int(time.time() // 30)
    for st in (now - 1, now, now + 1):
        if st > last_step and hmac.compare_digest(totp_at(secret, st), code): return st
    return None

def rate_limited(db, ip, limit=10, window=300):                 # stored in the database, so it holds across gunicorn workers
    if db.pg:
        db.run("SELECT pg_advisory_xact_lock(hashtext(?))", (ip,))
    now = time.time()
    db.run("DELETE FROM login_attempts WHERE ts < ?", (now - window,))
    db.run("INSERT INTO login_attempts VALUES(?,?)", (ip, now))
    n = db.run("SELECT COUNT(*) AS n FROM login_attempts WHERE ip=?", (ip,)).fetchone()["n"]
    db.commit(); return n > limit

def new_session(db, admin_id):
    tok, now = secrets.token_urlsafe(32), time.time()
    db.run("INSERT INTO sessions VALUES(?,?,?,?,?)",
           (hashlib.sha256(tok.encode()).hexdigest(), admin_id, now, now + IDLE, secrets.token_urlsafe(16))); db.commit()
    return tok
def get_session(db, tok):
    if not tok: return None
    h, now = hashlib.sha256(tok.encode()).hexdigest(), time.time()
    s = db.run("SELECT s.h, s.created, s.expires, s.csrf, a.email FROM sessions s JOIN admins a ON a.id=s.admin_id WHERE s.h=?", (h,)).fetchone()
    if not s or s["expires"] < now or s["created"] + ABSOLUTE < now:
        if s: db.run("DELETE FROM sessions WHERE h=?", (h,)); db.commit()
        return None
    db.run("UPDATE sessions SET expires=? WHERE h=?", (now + IDLE, h)); db.commit()
    return s

def login(db, email, pw, code, ip):
    email = email.strip().lower()
    # Run the expensive password check before taking a write lock.
    a = db.run("SELECT * FROM admins WHERE email=?", (email,)).fetchone()
    ok = check_pw(pw, a["pw"] if a else DUMMY)
    if a:
        if not db.pg:
            db.run("BEGIN IMMEDIATE")
        row = db.run("SELECT * FROM admins WHERE id=?" + (" FOR UPDATE" if db.pg else ""),
                     (a["id"],)).fetchone()
        now = time.time()
        if not row or row["pw"] != a["pw"] or row["email"] != email:
            audit(db, email, "login_fail", ip)
            return None
        if row["locked_until"] > now:
            audit(db, email, "locked_attempt", ip)
            return None
        step = totp_ok(row["totp"], code, row["last_step"]) if ok else None
        if step:
            db.run("UPDATE admins SET fails=0, locked_until=0, last_step=? WHERE id=?", (step, row["id"]))
            db.run("INSERT INTO audit VALUES(?,?,?,?)", (now, email, "login_ok", ip))
            return new_session(db, row["id"])
        fails = row["fails"] + 1
        lock = now + LOCK_SECS if fails >= MAX_FAILS else 0
        db.run("UPDATE admins SET fails=?, locked_until=? WHERE id=?", (0 if lock else fails, lock, row["id"]))
    audit(db, email, "login_fail", ip); return None

SIGNOUT = """<button id="so" style="position:fixed;right:12px;bottom:12px;z-index:50;padding:8px 14px;border-radius:6px;border:0;background:#c9962b;color:#1a1200;font:600 14px system-ui;cursor:pointer">Sign out</button><script>document.getElementById('so').onclick=async()=>{const m=await(await fetch('/api/me')).json();await fetch('/logout',{method:'POST',headers:{'X-CSRF-Token':m.csrf}});location='/login'}</script>"""

def current():
    return get_session(d(), request.cookies.get("sid"))

admin_invites.register(app, d, current, rate_limited, totp_ok, hash_pw, audit)
register(app, d, current)
applications.register(app,d,current)
register_landing_pages(app, d, current)
import growth
import ai_copy

@app.get("/api/generation-options")
def generation_options():
    if not current():
        return {"error":"Unauthorized"},401
    return {"hosted":ai_copy.hosted_enabled()}

growth.register(app,d,current)
jobber_auth.register(app,d,current)
operations.register(app,d,current)
appointments.register(app,d)
growth.search_routes(app,d)
acquisition.register(app,d,current)
import organic
organic.register(app,d)
portal.register(app,d,current,rate_limited,SECURE,hash_pw,check_pw,DUMMY)
@app.after_request
def headers(r):
    if r.status_code < 400:
        dispatch.wake(app,d)
    cache = "no-store"
    if request.endpoint == "static" and r.status_code in (200, 304):
        if request.path == "/static/market-v1.webp":
            cache = "public, max-age=31536000, immutable"
        elif request.path in ("/static/market.css", "/static/market-design.png", "/static/roofers/moran.png", "/static/roofers/abrc.png"):
            cache = "public, max-age=86400"
    r.headers.update({"Cache-Control": cache, "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                      "Referrer-Policy": "no-referrer", "Content-Security-Policy": CSP})
    return r

@app.get("/healthz")
def healthz(): return "ok"                                      # for the host's health check; reveals nothing

@app.get("/login")
def login_page(): return send_file(os.path.join(HERE, "login.html"))

@app.get("/admin")
@app.get("/dashboard")
def dashboard():                                                # THE gate: no valid session, no dashboard bytes
    if not current(): return redirect("/login")
    with open(DASH, encoding="utf-8") as f: page = f.read().replace("</body>", SIGNOUT + "</body>")
    return Response(page, mimetype="text/html")

@app.get("/api/me")
def me():
    s = current()
    return jsonify(email=s["email"], csrf=s["csrf"]) if s else (jsonify(error="unauthenticated"), 401)

@app.post("/login")
def do_login():
    db, ip = d(), request.remote_addr or "?"
    if rate_limited(db, ip): return jsonify(error="Too many attempts. Try again later."), 429
    j = request.get_json(silent=True) or {}
    if not isinstance(j, dict) or not all(isinstance(j.get(k), str) for k in ("email","password","code")):
        return jsonify(error="Bad request"), 400
    email, pw, code = j["email"].strip(), j["password"], j["code"].strip()
    if not email or len(email)>254 or not code.isascii() or not code.isdigit() or len(code)!=6:
        return jsonify(error="Invalid credentials"), 401
    tok = login(db, email, pw, code, ip)
    if not tok: return jsonify(error="Invalid credentials"), 401
    r = jsonify(ok=True)
    r.set_cookie("sid", tok, httponly=True, samesite="Strict", secure=SECURE, max_age=ABSOLUTE, path="/")
    return r

@app.post("/logout")
def do_logout():
    s = current()
    if not s or not hmac.compare_digest(request.headers.get("X-CSRF-Token", ""), s["csrf"]): return jsonify(error="Forbidden"), 403
    db = d(); db.run("DELETE FROM sessions WHERE h=?", (s["h"],)); db.commit(); audit(db, s["email"], "logout", request.remote_addr or "?")
    r = jsonify(ok=True); r.delete_cookie("sid", path="/"); return r

def create_admin(email):
    pw = getpass.getpass("Password (min 12 characters): ")
    if len(pw) < 12 or pw != getpass.getpass("Repeat: "): sys.exit("Too short, or the two entries differ.")
    secret = base64.b32encode(os.urandom(20)).decode()
    db = DB(DATABASE_URL); init_db(db)
    db.run("INSERT INTO admins(email,pw,totp) VALUES(?,?,?)", (email.lower(), hash_pw(pw), secret)); db.commit(); db.close()
    print("Add to your authenticator app (enter key manually, time-based):\n  Key:", secret,
          "\n  URI: otpauth://totp/Khadija:%s?secret=%s&issuer=Khadija" % (email, secret))

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "create-admin": create_admin(sys.argv[2])
    else:
        if not DATABASE_URL.startswith("postgres"):
            print("Local database:", os.path.abspath(DATABASE_URL))
        app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 8000)))
