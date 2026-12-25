import json
import os
import time
import unittest
from unittest.mock import patch
import test_delivery
import provider_metrics as metrics


class AutomationTests(unittest.TestCase):
    setUp=test_delivery.DeliveryTests.setUp
    change=test_delivery.DeliveryTests.change
    qualify=test_delivery.DeliveryTests.qualify

    def test_schedule(self):
        url="/api/contractors/"+self.cid+"/appointments"
        self.assertEqual(self.public.get(url).status_code,401)
        self.assertEqual(self.admin.post(url,json={}).status_code,403)
        def action(**data):
            return self.admin.post(url,json=data,headers=self.headers).status_code
        start=(int(time.time())//1800+2)*1800
        self.assertEqual(action(action="open",starts=start),200)
        self.assertEqual(action(action="open",starts=start),409)
        slot=self.admin.get(url).json[0]["id"]
        self.assertIn(slot,self.public.get(self.page["public_url"]).text)
        def book(name):
            return self.public.post(self.page["public_url"],json=dict(
                name=name,email="test@example.test",phone="4085550123",zip="94550",service="Roof Repair",
                message="Roof leak",street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",consent=True,version=self.page["version_id"],slot=slot)).status_code
        self.assertEqual(book("First"),201)
        self.assertEqual(book("Second"),409)
        self.assertEqual(action(action="confirm",id=slot),409)
        leads=self.admin.get("/api/leads").json
        self.assertEqual(len(leads),1)
        srv=test_delivery.fixtures.srv
        with srv.app.app_context():
            db=srv.d()
            db.run("UPDATE contact_checks SET mail_ok=1,sms_ok=1 WHERE ref=?",(leads[0]["verification_ref"],))
            db.commit()
        self.qualify("/api/leads/"+leads[0]["id"])
        self.assertEqual(action(action="confirm",id=slot),200)
        messages=self.admin.get("/api/leads/"+leads[0]["id"]+"/drafts").json["messages"]
        self.assertTrue(all("Confirmed" in m["body"] for m in messages))
        self.assertEqual(action(action="cancel",id=slot,previous="Open"),409)
        self.assertEqual(action(action="cancel",id=slot,previous="Confirmed"),200)
        self.assertEqual(action(action="open",starts=start),200)

    @patch("provider_metrics.fetch")
    def test_call_mapping(self,fetch):
        number="+12025550123"
        with patch.dict(os.environ,KHADIJA_CALL_NUMBERS=json.dumps({self.cid:number}),
                        TWILIO_ACCOUNT_SID="AC"+"1"*32,TWILIO_AUTH_TOKEN="fixture"):
            self.assertIn(number,self.public.get(self.page["public_url"]).text)
            fetch.return_value={"calls":[dict(to=number,direction="inbound",duration="15",
                start_time="Mon, 14 Dec 2026 15:00:00 +0000",status="completed")]}
            self.assertEqual(metrics.calls(number,"2026-12"),dict(inbound=1,completed=1,seconds=15))
            os.environ["KHADIJA_CALL_NUMBERS"]=json.dumps({self.cid:number,"other":number})
            self.assertIsNone(metrics.phone(self.cid))

    @patch("provider_metrics.fetch")
    def test_campaign(self,fetch):
        account="1234567890"
        row=dict(customer=dict(id=account,currencyCode="USD"),campaign=dict(id="42"),
                 metrics=dict(costMicros="10500000",clicks="20",conversions=0))
        fetch.side_effect=[dict(access_token="fake"),[dict(results=[row])]]
        with patch.dict(os.environ,GOOGLE_ADS_VERSION="v26",GOOGLE_ADS_CLIENT_ID="id",
                GOOGLE_ADS_CLIENT_SECRET="fake",GOOGLE_ADS_REFRESH_TOKEN="fake",GOOGLE_ADS_DEVELOPER_TOKEN="fake"):
            data=metrics.ads(account,"2026-12")
            self.assertEqual(data["review"],["42"])
            self.assertEqual(data["cost"],10.5)
            self.assertIn("searchStream",fetch.call_args.args[1])

    @patch("provider_metrics.calls",return_value=dict(inbound=4,completed=3,seconds=130))
    def test_isolation(self,calls):
        app=test_delivery.fixtures.srv
        with patch.dict(os.environ,KHADIJA_CALL_NUMBERS=json.dumps({self.cid:"+12025550123"})):
            with app.app.app_context():
                metrics.sync(app.d())
            def result():
                return self.admin.get("/api/growth-review").json[self.cid]["providers"]
            self.assertEqual(result()["calls"]["completed"],3)
            os.environ["KHADIJA_CALL_NUMBERS"]="{}"
            self.assertEqual(result(),{})

    def test_referrals(self):
        with patch.dict(os.environ,KHADIJA_REFERRAL_SITES=json.dumps({self.cid:["directory.test","other.test"]})):
            for site in ("directory.test","unapproved.test"):
                self.public.post(self.page["public_url"]+"/events/view?utm_medium=referral&partner="+site,
                                 headers={"X-Khadija-Event":"1"})
            traffic=self.admin.get("/api/dashboard").json["traffic"][self.cid]
            self.assertEqual(traffic["Referral / directory.test"]["view"],1)
            self.assertNotIn("unapproved.test",str(traffic))
            self.assertIn("other.test",self.admin.get("/api/growth-review").json[self.cid]["checks"]["Authority"])

    @patch("ai_copy.local_copy")
    def test_draft(self,model):
        import scheduled_copy
        import ai_copy
        ai_copy.REQUESTS.clear()
        self.addCleanup(ai_copy.REQUESTS.clear)
        model.return_value=dict(response=json.dumps(dict(headline="Does your roof need attention?",
            subheadline="Tell us about your project.",cta="Request a Quote",seo="Explore your roofing options.")))
        app=test_delivery.fixtures.srv
        with app.app.app_context():
            db=app.d()
            self.assertFalse(scheduled_copy.draft(db,self.cid,{"Conversion":"check"}))
            with patch.dict(os.environ,KHADIJA_AUTO_DRAFT_IDS=self.cid):
                self.assertTrue(scheduled_copy.draft(db,self.cid,{"Conversion":"check"}))
                self.assertFalse(scheduled_copy.draft(db,self.cid,{"Conversion":"check"}))
        model.assert_called_once()
        versions=self.admin.get("/api/landing-pages").json[0]
        self.assertEqual(versions["latest_version"],2)
        self.assertEqual(versions["published_version"],1)
        self.assertNotIn("Does your roof need attention?",self.public.get(self.page["public_url"]).text)
