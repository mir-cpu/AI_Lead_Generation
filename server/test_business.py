
"""Run separately from test_auth.py.
Supports SQLite and isolated local PostgreSQL testing.
"""
import os, tempfile, unittest
from pathlib import Path
from urllib.parse import urlsplit

TMP = tempfile.TemporaryDirectory()
test_url = os.environ.get("TEST_DATABASE_URL")

if test_url:
    target = urlsplit(test_url)

    if (
        target.scheme not in ("postgresql", "postgres")
        or target.hostname not in ("localhost", "127.0.0.1")
        or target.path != "/khadija_automated_test"
        or target.query
    ):
        raise RuntimeError(
            "Unsafe database target. Use local "
            "khadija_automated_test only."
        )

    os.environ["DATABASE_URL"] = test_url
    print("Testing with PostgreSQL: khadija_automated_test")
else:
    os.environ.pop("DATABASE_URL", None)
    os.environ["KHADIJA_DB"] = str(Path(TMP.name) / "test.db")
    print("Testing with temporary SQLite database")

import app as srv

class BusinessTests(unittest.TestCase):
    def setUp(self):
        with srv.app.app_context():
            db=srv.d()
            for t in ('billing_ledger','monthly_budgets','leads','contractors','sessions','admins'): db.run('DELETE FROM '+t)
            db.run('INSERT INTO admins(email,pw,totp) VALUES(?,?,?)',('test@example.test','unused','unused'))
            db.commit(); tok=srv.new_session(db,db.run('SELECT id FROM admins').fetchone()['id'])
        self.client=srv.app.test_client(); self.client.set_cookie('sid',tok)
        self.headers={'X-CSRF-Token':self.client.get('/api/me').json['csrf']}
        self.data=dict(name='Test Roofing',slug='test-roofing',monthly_budget_cents=50000,lead_price_cents=5000)
    def create(self): return self.client.post('/api/contractors',json=self.data,headers=self.headers)
    def test_auth(self): self.assertEqual(srv.app.test_client().get('/api/contractors').status_code,401)
    def test_csrf(self): self.assertEqual(self.client.post('/api/contractors',json=self.data).status_code,403)
    def test_persistence(self):
        r=self.create(); self.assertEqual(r.status_code,201); cid=r.json['id']; self.assertEqual(r.json['status'],'paused')
        self.assertEqual(self.client.patch('/api/contractors/'+cid,json={'monthly_budget_cents':60000},headers=self.headers).status_code,200)
        self.assertEqual(self.client.get('/api/contractors/'+cid).json['monthly_budget_cents'],60000)
        self.assertEqual(self.client.get('/api/dashboard').json['contractors'][0]['spent_cents'],0)
    def test_duplicate(self): self.create(); self.assertEqual(self.create().status_code,409)
    def test_invalid(self): self.data['lead_price_cents']=0; self.assertEqual(self.create().status_code,400)
    def test_missing(self): self.assertEqual(self.client.get('/api/contractors/missing').status_code,404)
if __name__=='__main__': unittest.main(verbosity=2)
