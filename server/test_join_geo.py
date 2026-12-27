import unittest, re
from unittest.mock import patch,MagicMock
import applications as a, location_review as geo
import test_business as tb
from isolated_tests import srv

class Join(unittest.TestCase):
    def setUp(self):
        tb.BusinessTests.setUp(self)
        with srv.app.app_context():
            db=srv.d()
            db.run("DELETE FROM roofer_applications")
            db.commit()
        self.guest=srv.app.test_client()
        self.form=dict(self.data,representative="Jordan Lee",agree="yes")
        self.api="/api/contractors/applications"
        self.enterContext(patch.object(a.gmail_sender,"connection",return_value=dict(owner="onecallonepro@gmail.com",mode="active")))
        self.enterContext(patch.object(a.gmail_sender,"unseal",return_value={}))
        self.sent=self.enterContext(patch.object(a.gmail_sender,"send",return_value="accepted"))
        self.check=self.enterContext(patch.object(a,"check_site",return_value="HTTPS reachable"))

    def apply(self):
        res=self.guest.post('/join',data=self.form)
        self.assertEqual(res.status_code,200,res.text[:80])
        ref=re.search('name="ref" value="(.*?)"',res.text)[1]
        code=re.search(r"\d{8}",self.sent.call_args.args[2]["body"])[0]
        return dict(ref=ref,code=code)

    def test_flow(self):
        self.assertIn("Send verification code",self.guest.get("/join").text)
        self.assertEqual(self.guest.get(self.api).status_code,401)
        body=self.apply()
        self.assertEqual(self.client.get(self.api).json,[])
        self.check.assert_not_called()
        self.assertEqual(self.guest.post('/join/confirm',data=body).status_code,200)
        self.assertEqual(self.guest.post('/join/confirm',data=body).status_code,400)
        rec=self.client.get(self.api).json[0]
        self.assertTrue(rec["aligned"])
        self.assertEqual(rec["site"],"HTTPS reachable")
        path=self.api+"/"+rec["id"]
        self.data.update(application_id=rec["id"],notification_emails=self.data["contact_email"])
        def create():
            return self.client.post("/api/contractors",headers=self.headers,json=self.data)
        self.assertEqual(create().status_code,409)
        self.assertEqual(self.client.post(path,json={"action":"approved"}).status_code,403)
        self.assertEqual(self.client.post(path,headers=self.headers,json={"action":"approved"}).status_code,200)
        self.data["notification_emails"]="other@example.com"
        self.assertEqual(create().status_code,409)
        self.data["notification_emails"]=self.data["contact_email"]
        self.assertEqual(create().status_code,201)
        self.assertEqual(self.client.get(self.api).json,[])
        self.data["slug"]="other-roofer"
        self.assertEqual(create().status_code,409)

    def test_local_pages(self):
        with patch("acquisition.inventory",return_value=[dict(areas={"94568","94583"},slug="fixture",company={"name":"Fixture"},services=["Roof Repair"],vid="x")]):
            for slug,word in (("dublin","roof weight"),("san-ramon","waterproof layer")):
                res=self.guest.get("/areas/"+slug)
                self.assertEqual(res.status_code,200)
                self.assertIn(word,res.text)
                self.assertNotIn("94582",res.text)

    def test_lead_only(self):
        self.assertEqual(self.guest.get('/api/leads/location-status').status_code,401)
        self.assertEqual(self.client.get('/api/leads/location-status').status_code,200)
        with patch.object(geo,'network') as lookup:
            self.guest.post('/join/confirm',data=self.apply())
            self.client.get(self.api)
            lookup.assert_not_called()

    def test_limits(self):
        body=self.apply()
        for i in range(5):
            self.assertEqual(self.guest.post('/join/confirm',data=dict(body,code="wrong")).status_code,400)
        self.assertEqual(self.guest.post('/join/confirm',data=body).status_code,400)
        self.apply()
        self.apply()
        self.assertEqual(self.guest.post('/join',data=self.form).status_code,429)
        self.check.assert_not_called()

    def test_invalid(self):
        for site in ("http://example.com","https://127.0.0.1","https://user@example.org","https://example.net:8080","https://localhost"):
            self.assertEqual(self.guest.post('/join',data=dict(self.form,website_url=site)).status_code,400)
        self.sent.assert_not_called()

class Location(unittest.TestCase):
    def test_local(self):
        with patch.object(a.socket,'getaddrinfo',return_value=[(0,0,0,0,('127.0.0.1',443))]),patch.object(a.socket,'create_connection') as conn:
            self.assertEqual(a.check_site("example.com"),"Unavailable")
            conn.assert_not_called()

    def test_consent(self):
        info=dict(property_city="Livermore",street="123 Test Street")
        with srv.app.test_request_context('/',environ_base={'REMOTE_ADDR':'8.8.8.8'}),patch.object(geo,'census',return_value="No street range found") as census,patch.dict(geo.readers,{4:MagicMock()}):
            geo.readers[4].get.return_value=dict(city="Livermore",country_code="US",state1="California")
            self.assertIn("same city",geo.assess(info,"94550")["network"])
            census.assert_not_called()
            report=geo.assess(dict(info,address_opt_in=True),"94566")
            self.assertIn("different city",report["network"])
            self.assertIn("Check city",report["city"])
            census.assert_called_once_with("123 Test Street","Livermore","94566")
            self.assertEqual(geo.network("127.0.0.1","Livermore"),"Unavailable")

