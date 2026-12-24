import base64
import json
import os
import unittest
from email import policy
from email.parser import BytesParser
from unittest.mock import patch
from urllib.parse import parse_qs,urlparse
from cryptography.fernet import Fernet
import gmail_sender as gm
import dispatch
import test_delivery as td

srv=td.fixtures.srv

class GmailTests(unittest.TestCase):
    quote=td.DeliveryTests.quote
    qualify=td.DeliveryTests.qualify
    change=td.DeliveryTests.change
    def setUp(self):
        td.DeliveryTests.setUp(self)
        with srv.app.app_context():
            db=srv.d()
            db.run("DELETE FROM gmail_authorization")
            db.commit()
            if not db.pg:
                self.skipTest("PostgreSQL required")
        self.enterContext(patch.dict(os.environ,KHADIJA_PUBLIC_ORIGIN="https://roof.example.test",
            GMAIL_ENCRYPTION_KEY=Fernet.generate_key().decode(),KHADIJA_AUTO_CHANNELS="{}"))
        self.enterContext(patch("dispatch.wake"))
        self.google=self.enterContext(patch("gmail_sender.google",side_effect=self.fake))
        self.resend=self.enterContext(patch("live_mail.submit"))
        self.mail=[]
        self.sender="sender@gmail.com"

    def tearDown(self):
        with srv.app.app_context():
            srv.d().run("DELETE FROM gmail_authorization")
            srv.d().commit()

    def fake(self,host,path,data=None,token=None):
        if host=="oauth2.googleapis.com":
            return dict(access_token="only-for-test",scope=gm.SCOPE,refresh_token="test-refresh")
        if host=="openidconnect.googleapis.com":
            return dict(email_verified=True,email=self.sender)
        self.assertEqual((host,path,token),("gmail.googleapis.com","/gmail/v1/users/me/messages/send","only-for-test"))
        self.mail.append(BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(json.loads(data)["raw"])))
        return {"id":"accepted"}

    def action(self,name,**args):
        return self.admin.post("/api/gmail",headers=self.headers,json=dict(action=name,sender=self.sender,**args))

    def connect(self):
        self.assertEqual(self.public.get("/api/gmail").status_code,401)
        self.assertEqual(self.admin.post("/api/gmail",json={"action":"disconnect"}).status_code,403)
        r=self.action("connect",id="abcde.apps.googleusercontent.com",secret="secret-for-test")
        args=parse_qs(urlparse(r.json["url"]).query)
        self.assertEqual(args["scope"],["openid email "+gm.SCOPE])
        self.assertNotIn("secret-for-test",r.text)
        data=dict(state=args["state"][0],code="temporary")
        self.assertIn("failed",self.admin.post(gm.CALLBACK,data=dict(state="wrong")).location)
        self.assertIn("connected",self.admin.post(gm.CALLBACK,data=data).location)
        self.assertIn("failed",self.admin.post(gm.CALLBACK,data=data).location)
        with srv.app.app_context():
            self.assertNotIn("test-refresh",gm.connection(srv.d())["encrypted"])
        self.assertEqual(self.action("activate").status_code,409)
        self.assertTrue(self.action("test").json["ok"])
        self.assertEqual(self.mail.pop()["To"],self.sender)
        self.assertEqual(self.action("test").status_code,409)
        self.assertTrue(self.action("activate").json["ok"])

    def drain(self):
        with srv.app.app_context():
            while dispatch.process_one(srv.d()):
                pass

    def test_flow(self):
        self.connect()
        path=self.quote("Homeowner")
        self.assertFalse(self.mail)
        self.qualify(path)
        self.drain()
        self.assertEqual(self.admin.get(path+"/drafts").json["automation"],{"gmail":"Accepted"})
        self.qualify(path,"Qualified")
        self.assertEqual(self.qualify(self.quote("Over budget")),"Budget hold")
        self.drain()
        self.assertEqual(len(self.mail),2)
        self.assertEqual(self.mail[1]["To"],"contact@example.com")
        self.assertIn("$0.00 available",self.mail[1].get_content())
        self.assertNotIn("user@example.com",self.mail[1].get_content())
        self.assertEqual(self.alert(),"Accepted")
        self.assertEqual(self.mail[0]["To"],"user@example.com")
        self.assertNotIn("[Demo]",self.mail[0]["Subject"])
        self.assertNotIn("408555",self.mail[0].get_content())
        self.resend.assert_not_called()

    def test_demo(self):
        self.connect()
        with patch("dispatch.demo_lead",return_value=True),patch("marketplace_launch.demo_lead",return_value=True):
            path=self.quote("Homeowner")
            self.qualify(path)
            self.drain()
        self.assertEqual(len(self.mail),1)
        self.assertIn("[Demo]",self.mail[0]["Subject"])
        self.assertEqual(self.mail[0]["To"],"user@example.com")
        self.resend.assert_not_called()

    def test_pause(self):
        self.connect()
        path=self.quote("Homeowner")
        self.qualify(path)
        self.action("pause")
        self.drain()
        self.assertFalse(self.mail)
        self.assertEqual(self.admin.get(path+"/drafts").json["automation"],{"gmail":"Skipped"})
        self.action("disconnect")
        self.assertEqual(self.admin.get("/api/gmail").json["mode"],"off")

    def test_ambiguous_failure(self):
        self.connect()
        path=self.quote("Homeowner")
        self.qualify(path)
        with patch("gmail_sender.send",side_effect=TimeoutError()) as send:
            self.drain()
            self.drain()
            self.assertEqual(send.call_count,2)
            self.assertEqual(self.alert(),"Needs review")
        self.assertEqual(self.admin.get(path+"/drafts").json["automation"],{"gmail":"Needs review"})
        self.resend.assert_not_called()


    def alert(self):
        return self.admin.get("/api/dashboard").json["contractors"][0]["budget_alert"]

    def test_partial_balance(self):
        self.connect()
        self.change(monthly_budget_cents=11000)
        self.qualify(self.quote("First"))
        self.drain()
        self.assertIsNone(self.alert())
        self.qualify(self.quote("Second"))
        self.drain()
        self.assertIn("$10.00 available",self.mail[-1].get_content())
        self.assertEqual(self.alert(),"Accepted")

    def test_hold_first(self):
        self.connect()
        self.change(monthly_budget_cents=1000)
        self.assertEqual(self.qualify(self.quote("First")),"Budget hold")
        self.drain()
        self.assertEqual(len(self.mail),1)
        self.assertEqual(self.mail[0]["To"],"contact@example.com")

    def test_replenished_before_send(self):
        self.connect()
        self.qualify(self.quote("First"))
        self.change(monthly_budget_cents=20000)
        self.drain()
        self.assertEqual(len(self.mail),1)
        self.assertEqual(self.alert(),"Skipped")

    def test_sandbox_warning(self):
        self.connect()
        path=self.quote("Sandbox")
        import budget
        with srv.app.app_context():
            db=srv.d()
            db.run("INSERT INTO budget_invites VALUES(?,?)",(self.cid,"fixture"))
            db.run("INSERT INTO budget_payments VALUES(?,?,?,?,?,?)",(self.cid,budget.month(),5000,"session",1,"attempt"))
            db.commit()
        self.qualify(path)
        self.drain()
        self.assertEqual(len(self.mail),2)
        self.assertIn("[Demo]",self.mail[1]["Subject"])
        self.assertIn("sandbox",self.mail[1].get_content())
