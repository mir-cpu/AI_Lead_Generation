import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import test_business as fixtures


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        f = fixtures.BusinessTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.admin, self.headers = f.client, f.headers
        self.public = fixtures.srv.app.test_client()
        f.data["monthly_budget_cents"] = 5000
        self.cid = f.create().json["id"]
        self.change(status="active")
        page = self.admin.post("/api/landing-pages/generate",json={"contractor_id":self.cid},headers=self.headers).json
        result = self.admin.post("/api/landing-pages/"+page["page_id"]+"/publish",
                                 json={"version":page["version"]},headers=self.headers)
        self.assertEqual(result.status_code,200)
        self.page = page

    def change(self, **data):
        self.assertEqual(self.admin.patch("/api/contractors/"+self.cid,json=data,headers=self.headers).status_code,200)

    def quote(self, name):
        data = dict(name=name,email="user@example.com",phone="4085550123",zip="94550",
                    service="Roof Repair",message="Roof leak",street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",consent=True,version=self.page["version_id"])
        self.assertEqual(self.public.post(self.page["public_url"],json=data).status_code,201)
        leads=self.admin.get("/api/leads").json
        lead=next(l for l in leads if l["customer_name"]==name)
        with fixtures.srv.app.app_context():
            db=fixtures.srv.d()
            db.run("UPDATE contact_checks SET mail_ok=1,sms_ok=1 WHERE ref=?",(lead["verification_ref"],))
            db.commit()
        return "/api/leads/"+lead["id"]

    def report(self):
        return self.admin.get("/api/dashboard").json["contractors"][0]

    def simulate(self,path):
        return self.admin.post(path+"/simulate",headers=self.headers).json

    def test_drafts_and_permissions(self):
        path=self.quote("Demo")
        self.assertEqual(self.public.get(path+"/drafts").status_code,401)
        self.assertEqual(self.public.post(path+"/simulate").status_code,401)
        self.assertEqual(self.admin.post(path+"/simulate").status_code,403)
        drafts=self.admin.get(path+"/drafts").json
        self.assertEqual(drafts["state"],"Draft")
        self.assertEqual([m["to"] for m in drafts["messages"]],["leads@example.com","user@example.com"])
        self.assertIn("Roof leak",drafts["messages"][0]["body"])
        self.assertIn("Test Roofing",drafts["messages"][1]["body"])
        self.assertEqual(self.report()["demo_used"],0)

    def qualify(self,path,previous="New",client=None):
        r=(client or self.admin).patch(path,headers=self.headers,json=dict(previous=previous,status="Qualified"))
        self.assertEqual(r.status_code,200)
        return r.json["status"]

    def test_limit_retry_and_price_snapshot(self):
        first,second=self.quote("First"),self.quote("Second")
        self.assertEqual(self.admin.post(first+"/simulate",headers=self.headers).status_code,409)
        self.assertEqual(self.qualify(first),"Qualified")
        self.assertEqual(self.report()["demo_used"],5000)
        self.assertEqual(self.simulate(first)["state"],"Simulated")
        self.assertTrue(self.simulate(first)["repeated"])
        self.assertEqual(self.qualify(second),"Budget hold")
        self.assertEqual(self.admin.post(second+"/simulate",headers=self.headers).status_code,409)
        self.assertEqual(self.report()["demo_capacity"],0)
        self.change(monthly_budget_cents=8000,lead_price_cents=3000)
        self.assertEqual(self.qualify(second,"Budget hold"),"Qualified")
        self.assertEqual(self.simulate(second)["state"],"Simulated")
        result=self.report()
        self.assertEqual((result["demo_used"],result["demo_count"],result["spent_cents"]),(8000,2,0))

    def test_month_and_paused(self):
        path=self.quote("Old")
        held=self.quote("Next")
        self.change(status="paused")
        self.assertEqual(self.qualify(path),"Budget hold")
        self.change(status="active")
        with patch("delivery.now_utc",return_value="2020-01-01T00:00:00+00:00"):
            self.assertEqual(self.qualify(path,"Budget hold"),"Qualified")
            self.assertEqual(self.qualify(held),"Budget hold")
        self.assertEqual(self.report()["demo_used"],0)
        self.assertEqual(self.qualify(held,"Budget hold"),"Qualified")
        self.assertEqual(self.report()["demo_used"],5000)

    def test_requalification_does_not_charge_twice(self):
        path=self.quote("Repeat")
        self.qualify(path)
        self.admin.patch(path,headers=self.headers,json=dict(previous="Qualified",status="Contacted"))
        self.change(lead_price_cents=3000)
        self.assertEqual(self.qualify(path,"Contacted"),"Qualified")
        self.assertEqual(self.report()["demo_used"],5000)

    def test_concurrent_cap(self):
        paths=[self.quote("One"),self.quote("Two")]
        sid=self.admin.get_cookie("sid").value
        def run(path):
            client=fixtures.srv.app.test_client()
            client.set_cookie("sid",sid)
            return self.qualify(path,client=client)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(run,paths)),["Budget hold","Qualified"])
        self.assertEqual(self.report()["demo_used"],5000)

    def test_monthly_report(self):
        def activity():
            return self.admin.get('/api/dashboard').json['activity']
        self.assertIsNone(activity()['conversion_pct'])
        path = self.quote('One')
        self.quote('Two')
        self.assertEqual(activity()['new'], 2)
        for previous,status in [('New','Qualified'), ('Qualified','Converted')]:
            result = self.admin.patch(path,headers=self.headers,json=dict(previous=previous,status=status))
            self.assertEqual(result.status_code,200)
            self.assertEqual(activity()[status.lower()],1)
        self.assertEqual(activity(),dict(received=2,new=1,qualified=0,converted=1,conversion_pct=50.0))
        self.assertEqual(self.report()['spent_cents'],0)

    def test_permission_and_paging(self):
        self.quote('First')
        self.quote('Second')
        with fixtures.srv.app.app_context():
            rows=fixtures.srv.d().run("SELECT wording FROM quote_permissions").fetchall()
            self.assertEqual(len(rows),2)
            self.assertIn("Test Roofing",rows[0]["wording"])
        self.assertEqual(len(self.admin.get("/api/leads?offset=1").json),1)
        self.assertEqual(self.admin.get("/api/leads?offset=-1").status_code,400)

    def test_throttle(self):
        with patch("time.time",return_value=1800000000):
            for _ in range(20):
                self.assertEqual(self.public.post(self.page["public_url"],json={}).status_code,400)
            self.assertEqual(self.public.post(self.page["public_url"],json={}).status_code,429)
        with patch("time.time",return_value=1800000301):
            self.assertEqual(self.public.post(self.page["public_url"],json={}).status_code,400)

    def test_live_email_off(self):
        path=self.quote("Local")
        self.assertFalse(self.admin.get(path+"/drafts").json["live"])
        self.assertEqual(self.admin.post(path+"/email/Customer",headers=self.headers).status_code,403)

    @patch("live_mail.submit",return_value="mock-receipt")
    def test_live_approval(self,send):
        import os
        path=self.quote("Live fixture")
        api=path+"/email/Contractor"
        with patch.dict(os.environ,KHADIJA_LIVE_EMAIL="1",RESEND_API_KEY="mock",
                        KHADIJA_FROM_EMAIL="demo@example.test"):
            preview=self.admin.get(path+"/drafts").json
            mail=preview["messages"][0]
            def approve():
                return self.admin.post(api,headers=self.headers,json=dict(approve=mail))
            self.assertEqual(self.admin.post(api,json={}).status_code,403)
            if not preview["live"]:
                self.assertEqual(approve().status_code,403)
                send.assert_not_called()
                return
            self.assertEqual(approve().status_code,409)
            self.admin.patch(path,headers=self.headers,json=dict(previous="New",status="Qualified"))
            self.assertEqual(self.admin.post(api,headers=self.headers,json={}).status_code,409)
            self.assertEqual(approve().status_code,200)
            self.assertEqual(approve().status_code,409)
            send.assert_called_once()
            self.assertEqual(self.admin.get(path+"/drafts").json["attempts"]["Contractor"],"Accepted")
            self.assertEqual(self.report()["spent_cents"],0)

    def test_channels_disabled(self):
        path=self.quote("Private")
        self.qualify(path)
        for kind in ("sms","checkout"):
            api=path+"/contractor/"+kind
            self.assertEqual(self.public.post(api).status_code,401)
            self.assertEqual(self.admin.post(api).status_code,403)
            self.assertEqual(self.admin.post(api,headers=self.headers).status_code,403)
        self.assertEqual(self.public.post("/stripe/webhook").status_code,404)

    @patch("channels.sms",return_value="SM_fixture")
    @patch("channels.checkout",return_value=("cs_test_fixture","https://checkout.stripe.com/test"))
    def test_approved_contractor_channels(self,checkout,sms):
        import os,json,time,hmac
        path=self.quote("Private")
        lid=path.split("/")[-1]
        self.qualify(path)
        with patch.dict(os.environ,KHADIJA_SMS="1",TWILIO_ACCOUNT_SID="mock",
             TWILIO_AUTH_TOKEN="mock",TWILIO_FROM="mock",KHADIJA_SMS_OPT_INS="{}",
             KHADIJA_CHECKOUT="1",STRIPE_SECRET_KEY="sk_test_mock",STRIPE_WEBHOOK_SECRET="whsec_mock"):
            def actions():
                return self.admin.get(path+"/drafts").json["actions"]
            self.assertNotIn("sms",actions())
            os.environ["KHADIJA_SMS_OPT_INS"]=json.dumps({self.cid:"+14085550100"})
            with fixtures.srv.app.app_context():
                if not fixtures.srv.d().pg:
                    self.assertFalse(actions())
                    return
            for kind in ("checkout","sms"):
                item=actions()[kind]
                api=path+"/contractor/"+kind
                self.assertEqual(self.admin.post(api,json={},headers=self.headers).status_code,409)
                self.assertEqual(self.admin.post(api,json=item,headers=self.headers).status_code,200)
                self.assertEqual(self.admin.post(api,json=item,headers=self.headers).status_code,409)
            sms.assert_called_once()
            checkout.assert_called_once()
            self.assertEqual(self.report()["paid_cents"],0)
            event=dict(id="evt_mock",object="event",type="checkout.session.completed",livemode=False,
                       data=dict(object=dict(id="cs_test_fixture",object="checkout.session",client_reference_id=lid,
                       metadata=dict(contractor_id=self.cid,lead_id=lid),amount_total=5000,currency="usd",mode="payment",payment_status="paid")))
            def notify(amount):
                event["data"]["object"]["amount_total"]=amount
                payload=json.dumps(event)
                t=str(int(time.time()))
                sig=hmac.digest(b"whsec_mock",(t+"."+payload).encode(),"sha256").hex()
                return self.public.post("/stripe/webhook",data=payload,content_type="application/json",
                    headers={"Stripe-Signature":"t="+t+",v1="+sig}).status_code
            self.assertEqual(self.public.post("/stripe/webhook",json={}).status_code,400)
            api=path+"/payment-status"
            self.assertEqual(self.public.post(api).status_code,401)
            self.assertEqual(self.admin.post(api).status_code,403)
            with patch("stripe.checkout.Session.retrieve") as lookup:
                session=dict(event["data"]["object"],status="open",livemode=False,payment_status="unpaid")
                lookup.return_value=session
                self.assertEqual(self.admin.post(api,headers=self.headers).json["state"],"Awaiting payment")
                lookup.return_value=dict(session,livemode=True)
                self.assertEqual(self.admin.post(api,headers=self.headers).status_code,502)
                self.assertEqual(self.report()["paid_cents"],0)
            event["type"]="checkout.session.expired"
            self.assertEqual(notify(5000),200)
            self.assertEqual(actions()["checkout"]["state"],"Expired")
            self.assertIsNone(actions()["checkout"]["checkout_url"])
            event["type"]="checkout.session.completed"
            self.assertEqual(notify(1),400)
            with patch("stripe.checkout.Session.retrieve",return_value=dict(session,status="complete",payment_status="paid")):
                self.assertEqual(self.admin.post(api,headers=self.headers).json["state"],"Paid")
                self.assertEqual(self.report()["paid_cents"],5000)
            self.assertEqual(notify(5000),200)
            self.assertEqual(notify(5000),200)
            self.assertEqual(self.report()["paid_cents"],5000)
            self.assertEqual(actions()["checkout"]["state"],"Paid")


