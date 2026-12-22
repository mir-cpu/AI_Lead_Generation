"""Exercises use only fixture credentials, isolated data and patched network boundaries."""
import json
import os
import unittest
from unittest.mock import patch
import dispatch
import test_delivery as td

srv=td.fixtures.srv

class AutoDelivery(unittest.TestCase):
    setUpBase=td.DeliveryTests.setUp
    quote=td.DeliveryTests.quote
    qualify=td.DeliveryTests.qualify
    change=td.DeliveryTests.change

    def setUp(self):
        self.setUpBase()
        with srv.app.app_context():
            if not srv.d().pg:
                self.skipTest("PostgreSQL queue")
        self.enterContext(patch("dispatch.wake"))
        self.enterContext(patch.dict(os.environ,
            KHADIJA_AUTO_CHANNELS=json.dumps({self.cid:list(dispatch.ORDER)}),
            KHADIJA_HOMEOWNER_EMAIL="0",KHADIJA_SMS="1",TWILIO_ACCOUNT_SID="mock",TWILIO_AUTH_TOKEN="mock",TWILIO_FROM="mock",
            KHADIJA_SMS_OPT_INS=json.dumps({self.cid:"+14085550100"}),
            KHADIJA_CHECKOUT="1",STRIPE_SECRET_KEY="sk_test_mock",STRIPE_WEBHOOK_SECRET="whsec_mock",
            KHADIJA_LIVE_EMAIL="1",KHADIJA_FROM_EMAIL="alerts@example.com",RESEND_API_KEY="mock",
            KHADIJA_JOBBER="1",JOBBER_VERSION="2026-01-01",
            JOBBER_GRANTS=json.dumps({self.cid:dict(account="example",access_token="mock")})))
        self.mail=self.enterContext(patch("live_mail.submit",return_value="mail-id"))
        self.sms=self.enterContext(patch("channels.sms",return_value="sms-id"))
        self.jobber=self.enterContext(patch("jobber.create",return_value="client-id"))
        self.stripe=self.enterContext(patch("channels.checkout",
            return_value=("cs_test_fixture","https://checkout.stripe.com/test")))

    def states(self,path):
        return self.admin.get(path+"/drafts").json["automation"]

    def drain(self):
        with srv.app.app_context():
            while dispatch.process_one(srv.d()):
                pass

    def test_homeowner(self):
        os.environ.update(KHADIJA_AUTO_CHANNELS="{}",KHADIJA_HOMEOWNER_EMAIL="1")
        path=self.quote("Test Homeowner")
        self.qualify(path)
        self.assertEqual(self.states(path),{"homeowner":"Queued"})
        held=self.quote("Held")
        self.assertEqual(self.qualify(held),"Budget hold")
        self.assertEqual(self.states(held),{})
        self.drain()
        self.assertEqual(self.states(path),{"homeowner":"Accepted"})
        self.qualify(path,"Qualified")
        self.drain()
        self.mail.assert_called_once()
        payload=json.loads(self.mail.call_args.args[0])
        self.assertEqual(payload["to"],["user@example.com"])
        self.assertIn("qualified",payload["subject"])
        self.assertNotIn("408555",payload["text"])

    def test_homeowner_sender_lock(self):
        os.environ.update(KHADIJA_AUTO_CHANNELS="{}",KHADIJA_HOMEOWNER_EMAIL="1",
                          KHADIJA_FROM_EMAIL="onboarding@resend.dev")
        path=self.quote("Demo")
        self.qualify(path)
        self.drain()
        self.mail.assert_not_called()
        endpoint="/api/homeowner-email"
        self.assertEqual(self.public.get(endpoint).status_code,401)
        self.assertEqual(self.admin.post(endpoint,json={"check":True}).status_code,403)
        self.change(slug="khadija-private-pilot-1217")
        send=lambda:self.admin.post(endpoint,json={"check":True},headers=self.headers)
        self.assertEqual(send().status_code,200)
        self.assertEqual(send().status_code,409)
        self.mail.assert_called_once()
        self.assertEqual(json.loads(self.mail.call_args.args[0])["to"],["contact@example.com"])

    def test_qualified_once(self):
        path=self.quote("Jordan Example")
        self.assertEqual(self.states(path),{})
        self.qualify(path)
        self.assertEqual(self.states(path),dict.fromkeys(dispatch.ORDER,"Queued"))
        held=self.quote("Second Person")
        self.assertEqual(self.qualify(held),"Budget hold")
        self.assertEqual(self.states(held),{})
        self.drain()
        self.assertEqual(self.states(path),dict(email="Accepted",sms="Accepted",
                         jobber="Client created",checkout="Awaiting payment"))
        self.qualify(path,"Qualified")
        self.drain()
        for mock in (self.mail,self.sms,self.jobber,self.stripe):
            mock.assert_called_once()
        self.assertEqual(json.loads(self.mail.call_args.args[0])["to"],["leads@example.com"])
        self.assertEqual(self.sms.call_args.args[0],"+14085550100")
        self.assertNotIn("Jordan",self.sms.call_args.args[1])
        self.assertEqual(self.stripe.call_args.args[0]["amount_cents"],5000)

    def test_changed_targets(self):
        path=self.quote("Jordan Example")
        self.qualify(path)
        self.change(notification_emails='other@example.com')
        os.environ["KHADIJA_SMS_OPT_INS"]="{}"
        os.environ["KHADIJA_JOBBER"]="0"
        os.environ["KHADIJA_CHECKOUT"]="0"
        self.drain()
        self.assertEqual(self.states(path),dict.fromkeys(dispatch.ORDER,"Skipped"))
        for mock in (self.mail,self.sms,self.jobber,self.stripe):
            mock.assert_not_called()

    def test_hold_on_ambiguous_provider(self):
        self.sms.side_effect=TimeoutError()
        os.environ["KHADIJA_AUTO_CHANNELS"]=json.dumps({self.cid:["sms","email"]})
        path=self.quote("Jordan Example")
        self.qualify(path)
        self.drain()
        self.drain()
        self.assertEqual(self.states(path),{"sms":"Needs review","email":"Accepted"})
        self.sms.assert_called_once()
        self.jobber.assert_not_called()
        self.stripe.assert_not_called()

    def test_no_permission(self):
        os.environ["KHADIJA_SMS_OPT_INS"]="{}"
        os.environ["KHADIJA_AUTO_CHANNELS"]=json.dumps({self.cid:["sms"]})
        path=self.quote("Jordan Example")
        self.qualify(path)
        self.assertEqual(self.states(path),{"sms":"Not ready"})
        self.drain()
        self.sms.assert_not_called()

    def test_demo_lock_and_revocation(self):
        path=self.quote("Jordan Example")
        with patch("dispatch.demo_lead",return_value=True):
            self.qualify(path)
        self.assertEqual(self.states(path),{})
        self.qualify(path,"Qualified")
        self.change(status="paused")
        self.drain()
        self.assertEqual(self.states(path),dict.fromkeys(dispatch.ORDER,"Skipped"))
        for mock in (self.mail,self.sms,self.jobber,self.stripe):
            mock.assert_not_called()

    def test_payment_link_is_private(self):
        path=self.quote("Jordan Example")
        self.qualify(path)
        self.drain()
        self.assertNotIn(b'checkout.stripe.com/test',self.public.get('/portal').data)
        code=self.admin.post('/api/contractors/'+self.cid+'/portal',headers=self.headers,
                             json={'action':'issue'}).json['code']
        pw="A temporary test password"
        response=self.public.post('/portal/setup',headers={'X-Portal':'login'},
            data=dict(code=code,email='contact@example.com',password=pw,confirm=pw))
        self.assertEqual(response.status_code,200)
        self.assertIn(b'https://checkout.stripe.com/test',self.public.get('/portal').data)
