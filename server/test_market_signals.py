import unittest
from unittest.mock import patch
import test_acquisition as a
import market_signals as m

class Signals(unittest.TestCase):
    def test_terms(self):
        self.assertEqual(m.SITE,"https://onecallonepro.com/")
        rows=m.tracked_queries([dict(keys=["one call one PRO"],clicks=2,impressions=9,position=3.84),
                                dict(keys=["private unrelated query"],impressions=1)])
        self.assertEqual(len(rows),10)
        self.assertEqual(rows[0]["position"],3.8)
        self.assertNotIn("clicks",rows[1])
        self.assertNotIn("private",str(rows))

    def test_draft(self):
        f=a.AcquisitionTests()
        f.setUp()
        srv=a.fixtures.srv
        with srv.app.app_context(), patch.object(m,"weather",side_effect=lambda z:dict(city="Livermore",wet=z=="94550",forecast="Rain")):
            db=srv.d()
            with patch.object(m,"coverage",return_value={("94550","Roof Replacement")}),patch.object(m,"get",return_value="test"),patch.object(m.auth,"unseal",return_value={"refresh":"test"}),patch.object(m.auth,"exchange",return_value={"access_token":"test"}),patch.object(m,"search",return_value=[dict(keys=["replace roof 94550"],impressions=7)]):
                m.scan(db)
                m.scan(db)
            items=[c for c in f.state()["campaigns"] if c.get("reason") and c["service"]=="Roof Replacement"]
            self.assertEqual(len(items),1)
            self.assertNotIn("link",items[0])
            self.assertIn("7 ZIP",items[0]["reason"])
            self.assertEqual(f.action(action="approve",id=items[0]["id"]).status_code,200)
            self.assertTrue(any(c.get("link") and c["id"]==items[0]["id"] for c in f.state()["campaigns"]))
            with patch.object(m,"weather",side_effect=TimeoutError):
                m.scan(db)
            self.assertEqual(f.state()["signals"]["forecasts"],{})

    def test_rain(self):
        with patch.object(m,"fetch",side_effect=[{"places":[{"latitude":37,"longitude":-121,"place name":"Livermore"}]},{"properties":{"forecast":"https://api.weather.gov/gridpoints/MTR/10,20/forecast"}},{"properties":{"periods":[{"endTime":"2099-01-01T00:00:00Z","shortForecast":"Rain"}]}}]):
            w=m.weather("94550")
        self.assertTrue(w["wet"])
        self.assertEqual(len(m.analyze([("94550","Roof Repair"),("94550","Re-Roofing")],[],{"94550":w})),1)
        self.assertFalse(m.analyze([("94550","Roof Repair")],[dict(keys=["roof repair 94551"],impressions=10)],{}))

    def test_consent(self):
        from urllib.parse import urlparse,parse_qs
        from cryptography.fernet import Fernet
        f=a.AcquisitionTests()
        f.setUp()
        srv=a.fixtures.srv
        with patch.dict(m.os.environ,GMAIL_ENCRYPTION_KEY=Fernet.generate_key().decode()),patch.object(m.auth,"callback",return_value=m.SITE+"oauth/gmail/callback"),patch.object(m.auth,"connection",return_value={"mode":"connected","encrypted":m.auth.seal(dict(id="test",secret="test"))}):
            params=parse_qs(urlparse(f.action(action="connect_search").json["url"]).query)
            self.assertEqual(params["scope"],[m.SCOPE])
            payload=dict(state=params["state"][0],code="fixture")
            with patch.object(m.auth,"exchange",return_value=dict(scope=m.SCOPE,refresh_token="offline",access_token="temp")),patch.object(m,"search",return_value=[]):
                self.assertEqual(f.admin.post("/oauth/gmail/callback",data=payload).status_code,303)
                self.assertEqual(f.admin.post("/oauth/gmail/callback",data=payload).status_code,400)
                self.assertTrue(f.state()["connected"])
            with srv.app.app_context():
                db=srv.d()
                db.run("DELETE FROM market_state WHERE k='google:onecallonepro.com'")
                db.commit()
                with patch.object(m,"coverage",return_value={("95112","Roof Repair"),("95112","Roof Inspection")}), patch.object(m,"weather",return_value=dict(city="San Jose",wet=True,forecast="Rain")):
                    m.scan(db)
                item=next(c for c in f.state()["campaigns"] if c.get("reason") and c["area"]=="95112")
                f.action(action="dismiss",id=item["id"])
                f.action(action="approve",id=item["id"])
                self.assertFalse(any(c["id"]==item["id"] for c in f.state()["campaigns"]))
                self.assertEqual(db.run("SELECT COUNT(*) AS n FROM market_drafts WHERE dismissed=1").fetchone()["n"],1)
