"""Run:  python test_auth.py
Against Postgres:  set TEST_DATABASE_URL=postgresql://...   then run again (use a throwaway database: it clears the tables)."""
import json, os, tempfile, time, unittest
from isolated_tests import srv
EMAIL, PW, SECRET = "admin@khadija.test", "correct horse battery", "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
def sql(q, a=()):
    db = srv.DB(srv.DATABASE_URL); cur = db.run(q, a); rows = cur.fetchall() if cur.description else []; db.commit(); db.close(); return rows
TEST_HASH = srv.hash_pw(PW)
def code(): return srv.totp_at(SECRET, int(time.time() // 30))
def login(cl, pw=PW, cd=None, email=EMAIL): return cl.post("/login", json={"email": email, "password": pw, "code": cd or code()})

class T(unittest.TestCase):
    def setUp(self):
        for table in ("sessions", "audit", "login_attempts", "admins"):
            sql("DELETE FROM " + table)
        sql("INSERT INTO admins(email,pw,totp) VALUES(?,?,?)", (EMAIL, TEST_HASH, SECRET))
        self.cl = srv.app.test_client()
    def test_simultaneous_code(self):
        from concurrent.futures import ThreadPoolExecutor
        value = code()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: login(srv.app.test_client(), cd=value).status_code, range(2)))
        self.assertEqual(sorted(results), [200,401])

    def test_trim_email(self):
        self.assertEqual(login(self.cl,email=" "+EMAIL.upper()+" ").status_code,200)

    def test_invalid_json_shape(self):
        self.assertEqual(self.cl.post("/login",json=[1]).status_code,400)

    def test_dashboard_requires_login(self):
        r = self.cl.get("/dashboard"); self.assertEqual((r.status_code, r.headers["Location"]), (302, "/login")); self.assertNotIn(b"SECRET", r.data)
    def test_wrong_password_and_unknown_email_look_identical(self):
        a = login(self.cl, pw="wrong password!!"); b = login(self.cl, email="nobody@x.test")
        self.assertEqual((a.status_code, a.data), (b.status_code, b.data)); self.assertEqual(a.status_code, 401)
    def test_second_factor_is_required(self): self.assertEqual(login(self.cl, cd="000000").status_code, 401)
    def test_happy_path_and_cookie_flags(self):
        r = login(self.cl); self.assertEqual(r.status_code, 200)
        ck = r.headers["Set-Cookie"]; self.assertIn("HttpOnly", ck); self.assertIn("SameSite=Strict", ck)
        r = self.cl.get("/dashboard"); self.assertEqual(r.status_code, 200); self.assertIn(b"view", r.data); self.assertIn(b"Sign out", r.data)
    def test_totp_code_cannot_be_replayed(self):
        cd = code(); self.assertEqual(login(self.cl, cd=cd).status_code, 200); self.assertEqual(login(srv.app.test_client(), cd=cd).status_code, 401)
    def test_account_locks_after_repeated_failures(self):
        for _ in range(srv.MAX_FAILS): login(self.cl, pw="wrong password!!")
        self.assertEqual(login(self.cl).status_code, 401)
    def test_ip_rate_limit(self):
        self.assertIn(429, [login(self.cl, email="x@x.test", pw="y" * 12).status_code for _ in range(12)])
    def test_logout_needs_csrf_token_then_kills_session(self):
        login(self.cl); self.assertEqual(self.cl.post("/logout").status_code, 403)
        tok = self.cl.get("/api/me").get_json()["csrf"]
        self.assertEqual(self.cl.post("/logout", headers={"X-CSRF-Token": tok}).status_code, 200)
        self.assertEqual(self.cl.get("/dashboard").status_code, 302)
    def test_idle_session_expires(self):
        login(self.cl); sql("UPDATE sessions SET expires=?", (time.time() - 1,)); self.assertEqual(self.cl.get("/dashboard").status_code, 302)
    def test_secrets_are_not_stored_in_plaintext(self):
        tok = login(self.cl).headers["Set-Cookie"].split(";")[0].split("=")[1]
        self.assertNotIn(tok, str([dict(x) for x in sql("SELECT * FROM sessions")]))
        self.assertTrue(sql("SELECT pw FROM admins")[0]["pw"].startswith("scrypt$"))
    def test_security_headers_and_health(self):
        with self.cl.get("/login") as response: h = response.headers
        for k in ("Content-Security-Policy", "X-Frame-Options", "X-Content-Type-Options", "Cache-Control"): self.assertIn(k, h)
        self.assertEqual(self.cl.get("/healthz").data, b"ok")
    def test_oversized_login_body_rejected(self):
        self.assertEqual(self.cl.post("/login", data="x" * 5000, content_type="application/json").status_code, 413)

if __name__ == "__main__": unittest.main(verbosity=2)
