import os, unittest, test_business
from types import SimpleNamespace as NS
from unittest.mock import patch
import budget

class Funding(unittest.TestCase):
    setUp=test_business.BusinessTests.setUp
    create=test_business.BusinessTests.create

    @patch.dict(os.environ,KHADIJA_PREPAID_SANDBOX="1",STRIPE_SECRET_KEY="sk_test_fake")
    def test_checkout(self):
        cid=self.create().json["id"]
        url="/api/contractors/"+cid
        activate=lambda:self.client.patch(url,json={"status":"active"},headers=self.headers)
        self.assertEqual(activate().status_code,409)
        self.assertEqual(self.client.post("/api/landing-pages/generate",json={"contractor_id":cid},headers=self.headers).status_code,409)
        path="/budget/"+self.client.get("/api/contractors/funding").json[0]["token"]
        self.assertEqual(self.client.get(path+"?return=1").status_code,200)
        pay=lambda:self.client.post(path,json={"amount":"600"},headers={"X-Budget":"checkout"})
        with patch.dict(os.environ,STRIPE_SECRET_KEY="sk_live_fake"):
            self.assertEqual(pay().status_code,503)
        s=NS(id="cs_test_fake",status="open",url="https://checkout.stripe.com/test",livemode=False,
             client_reference_id=cid,metadata=NS(period=budget.month()),mode="payment",
             payment_status="unpaid",amount_total=60000,currency="usd")
        with patch("stripe.checkout.Session.create",return_value=s) as make,patch("stripe.checkout.Session.retrieve",return_value=s):
            self.assertEqual(pay().json["url"],s.url)
            pay()
            self.assertEqual(activate().status_code,409)
            s.status="complete"
            s.payment_status="paid"
            s.amount_total=50000
            self.assertEqual(pay().status_code,409)
            s.amount_total=60000
            self.assertTrue(pay().json["paid"])
            self.assertTrue(pay().json["paid"])
            make.assert_called_once()
        self.assertEqual(activate().json["monthly_budget_cents"],60000)
        code=self.client.post(url+"/portal",json={"action":"issue"},headers=self.headers).json["code"]
        guest=test_business.srv.app.test_client()
        self.assertNotIn(b"View receipt",guest.get("/portal").data)
        pw="Temporary demo password 123!"
        self.assertEqual(guest.post("/portal/setup",data=dict(email=self.data["contact_email"],code=code,password=pw,confirm=pw),headers={"X-Portal":"login"}).status_code,200)
        page=guest.get("/portal").data
        self.assertIn(b"View receipt",page)
        self.assertIn(b"$600.00",page)
        self.assertIn(path.encode(),page)
        with patch("budget.month",return_value="2099-01"):
            self.assertEqual(activate().status_code,409)


    @patch.dict(os.environ,KHADIJA_PREPAID_SANDBOX="1")
    def test_invite(self):
        from test_business import srv
        with patch("gmail_sender.connection",return_value=dict(owner='sender@example.com',**{"mode":"active"})), patch("gmail_sender.unseal",return_value={}),patch("gmail_sender.send") as send:
            cid=self.create().json["id"]
            with srv.app.app_context():
                budget.invite(srv.d(),cid)
                info=budget.billing(srv.d(),cid,budget.month())
                self.assertFalse(info["paid"])
                self.assertIn("/budget/"+info["token"],send.call_args.args[2]["body"])
                self.assertEqual(send.call_args.args[1],self.data["contact_email"])
                send.assert_called_once()
            self.assertEqual(self.client.get("/api/contractors/funding").json[0]["invitation"],"Sent via Gmail")

    @patch.dict(os.environ,KHADIJA_PREPAID_SANDBOX="1",STRIPE_SECRET_KEY="sk_test_fake",
                STRIPE_BUDGET_TEST_WEBHOOK_SECRET="whsec_demo",KHADIJA_BUDGET_MODE="sandbox")
    def test_events_and_renewal(self):
        self.exercise(False)

    @patch.dict(os.environ,KHADIJA_PREPAID_SANDBOX="1",STRIPE_BUDGET_LIVE_KEY="sk_live_fake",
                STRIPE_BUDGET_LIVE_WEBHOOK_SECRET="whsec_demo",KHADIJA_BUDGET_MODE="live",
                KHADIJA_BUDGET_LIVE_APPROVED="1")
    def test_live_simulated(self):
        with patch.dict(os.environ,KHADIJA_BUDGET_LIVE_APPROVED="0"):
            self.assertEqual(self.create().status_code,503)
        with patch.dict(os.environ,STRIPE_BUDGET_LIVE_KEY="sk_test_wrong"):
            self.assertEqual(self.create().status_code,503)
        self.exercise(True)

    def exercise(self,live):
        import json,time,hmac,hashlib
        cid=self.create().json["id"]
        path="/budget/"+self.client.get("/api/contractors/funding").json[0]["token"]
        activate=lambda:self.client.patch("/api/contractors/"+cid,json={"status":"active"},headers=self.headers)
        self.assertEqual(activate().status_code,409)
        with patch.dict(os.environ,KHADIJA_BUDGET_MODE="sandbox" if live else "live"):
            self.assertEqual(self.client.get(path).status_code,409)
        def webhook(s,secret=b"whsec_demo",kind="checkout.session.completed",path="/stripe/budget-webhook"):
            payload=json.dumps(dict(id="evt_synthetic",object="event",type=kind,livemode=live,data=dict(object=s)))
            ts=str(int(time.time()))
            sig=hmac.new(secret,(ts+"."+payload).encode(),hashlib.sha256).hexdigest()
            return self.client.post(path,data=payload,content_type="application/json",
                headers={"Stripe-Signature":"t="+ts+",v1="+sig}).status_code
        def fake(**kw):
            self.assertTrue(kw["api_key"].startswith("sk_live_" if live else "sk_test_"))
            return NS(id="cs_"+kw["metadata"]["attempt"],livemode=live,status="open",url="https://checkout.stripe.com/test")
        with patch("stripe.checkout.Session.create",side_effect=fake) as create:
            for period,amount in (("2098-12",500),("2099-01",650)):
                with patch("budget.month",return_value=period),patch("budget.datetime") as dt:
                    from datetime import datetime,timezone
                    dt.side_effect=datetime
                    dt.now.return_value=datetime.fromisoformat(period+"-03").replace(tzinfo=timezone.utc)
                    self.assertEqual(activate().status_code,409)
                    pay=lambda **kw:self.client.post(path,json=dict(amount=amount,period=period,**kw),headers={"X-Budget":"checkout"})
                    if live:
                        self.assertEqual(pay().status_code,409)
                    self.assertEqual(pay(accept=True).status_code,200)
                    meta=create.call_args.kwargs["metadata"]
                    s=dict(id="cs_"+meta["attempt"],object="checkout.session",status="complete",payment_status="paid",
                           mode="payment",amount_total=amount*100,currency="usd",metadata=meta,client_reference_id=cid,livemode=live)
                    self.assertEqual(webhook(s,b"wrong"),400)
                    for key,value in (("currency","eur"),("amount_total",42),("payment_status","unpaid"),("client_reference_id","wrong"),("livemode",not live),("metadata",dict(meta,attempt="bad"))):
                        self.assertEqual(webhook(dict(s,**{key:value})),400)
                    self.assertEqual(activate().status_code,409)
                    if not live:
                        with patch.dict(os.environ,STRIPE_WEBHOOK_SECRET="whsec_demo"):
                            self.assertEqual(webhook(s,path="/stripe/webhook"),200)
                    self.assertEqual(webhook(s),200)
                    self.assertEqual(webhook(s),200)
                    self.assertEqual(activate().json["monthly_budget_cents"],amount*100)
                    self.assertTrue(pay(check=True).json["paid"])
                    self.assertIn("Payment verified",self.client.get(path).text)
                    self.assertEqual(webhook(dict(s,status="expired"),kind="checkout.session.expired"),200)
                    self.assertTrue(pay(check=True).json["paid"])
            self.assertEqual(create.call_count,2)
