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
        with patch("budget.month",return_value="2099-01"):
            self.assertEqual(activate().status_code,409)

