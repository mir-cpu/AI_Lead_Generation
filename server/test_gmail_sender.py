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

    @patch.dict(os.environ,KHADIJA_QUOTE_CODES="verify-trial",QUOTE_CODE_SECRET="k"*40,
                QUOTE_CODE_DAILY_LIMIT="1",QUOTE_TEST_EMAIL="another@example.com",QUOTE_TEST_PHONE="+14085550131",
                QUOTE_VERIFY_KEY_SID="SK"+"a"*32,QUOTE_VERIFY_KEY_SECRET="x"*32,TWILIO_VERIFY_SERVICE_SID="VA"+"b"*32)
    @patch("contact_check.verify_request")
    def test_verified_quote(self,verify):
        import re
        self.connect()
        data=dict(name="Taylor",email="sample@example.com",phone="4085550131",zip="94550",
                  service="Roof Repair",message="Leak",street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",consent=True,version=self.page["version_id"])
        ref=self.public.post(self.page["public_url"],json=data).json["verification"]
        path="/api/leads/"+self.admin.get("/api/leads").json[0]["id"]
        def check(code=None):
            return self.public.post("/quote-code",json=dict(ref=ref,action="check" if code else "start",code=code))
        def blocked():
            self.assertEqual(self.admin.patch(path,headers=self.headers,json=dict(previous="New",status="Qualified")).status_code,409)
        blocked()
        from test_showcase import provider
        verify.side_effect=provider
        self.assertEqual(check().json["channel"],"sms")
        self.assertFalse(self.mail)
        self.assertTrue(check("777777").json["done"])
        self.assertTrue(check().json["done"])
        self.assertTrue(self.admin.get("/api/leads").json[0]["sms_ok"])
        self.assertEqual(self.qualify(path),"Qualified")
        self.drain()
        self.qualify(path,"Qualified")
        self.drain()
        self.assertCountEqual([str(m["To"]) for m in self.mail],[data["email"],"contact@example.com"])
        self.assertEqual(self.alert(),"Accepted")
        self.assertEqual(self.admin.get(path+"/drafts").json["automation"],{"gmail":"Accepted"})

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

    def test_policy_links(self):
        home=self.public.get("/")
        self.assertEqual(home.status_code,200)
        for path in ("/privacy","/terms"):
            self.assertIn('href="'+path+'"',home.text)
            page=self.public.get(path)
            self.assertEqual(page.status_code,200)
            self.assertIn("onecallonepro@gmail.com",page.text)

    def test_rehearsal(self):
        self.sender="onecallonepro@gmail.com"
        self.connect()
        before=self.admin.get("/api/leads").json
        result=self.action("rehearse")
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(len(self.mail),2)
        for msg in self.mail:
            self.assertEqual(msg["To"],self.sender)
            self.assertIn(self.sender,str(msg["Reply-To"]))
            self.assertIn(result.json["reference"],msg.get_content())
        self.assertEqual(self.admin.get("/api/leads").json,before)
        self.assertEqual(self.action("rehearse").status_code,429)
        self.resend.assert_not_called()

    def test_active_check(self):
        self.connect()
        self.assertEqual(self.action("selfcheck",to="other@example.com").status_code,200)
        self.assertEqual(str(self.mail[-1]["To"]),self.sender)
        self.assertEqual(self.action("selfcheck").status_code,429)
        self.assertEqual(self.admin.get("/api/gmail").json["mode"],"active")

    def test_brand_switch(self):
        import contractor_mail as cm
        self.sender=cm.SENDER
        self.connect()
        def switch(identity):
            r=self.action("brand")
            state=parse_qs(urlparse(r.json["url"]).query)["state"][0]
            with patch.object(self,"sender",identity):
                return self.admin.post(gm.CALLBACK,data=dict(state=state,code="temporary")).location
        self.assertIn("failed",switch("other@gmail.com"))
        self.assertFalse(self.mail)
        with patch("gmail_sender.send",side_effect=TimeoutError()):
            self.assertIn("failed",switch(cm.BRAND_SENDER))
        self.assertEqual(self.admin.get("/api/gmail").json["sender"],cm.SENDER)
        self.assertIn("renewed",switch(cm.BRAND_SENDER))
        self.assertEqual(self.admin.get("/api/gmail").json["sender"],cm.BRAND_SENDER)
        self.assertEqual([str(m["To"]) for m in self.mail],[cm.SENDER]*2)
        self.assertTrue(all(cm.BRAND_SENDER in str(m["From"]) for m in self.mail))

    def test_new_sender_delivery(self):
        import contractor_mail as cm
        with patch.object(cm,"SENDER",cm.BRAND_SENDER):
            self.test_listing_delivery()

    def test_renew(self):
        self.connect()
        for wrong in (True,False):
            r=self.action("renew")
            state=parse_qs(urlparse(r.json["url"]).query)["state"][0]
            self.assertNotIn("secret-for-test",r.text)
            with srv.app.app_context():
                before=gm.connection(srv.d())["encrypted"]
            with patch.object(self,"sender","other@gmail.com" if wrong else self.sender):
                response=self.admin.post(gm.CALLBACK,data=dict(state=state,code="temporary"))
            self.assertIn("failed" if wrong else "renewed",response.location)
            with srv.app.app_context():
                after=gm.connection(srv.d())
                self.assertEqual(after["mode"],"active")
                self.assertEqual(after["encrypted"]==before,wrong)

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

    def prepare_listings(self):
        import marketplace_launch as launch,contractor_mail
        self.assertEqual(contractor_mail.APPROVED,{"abrc","moran"})
        self.sender=contractor_mail.SENDER
        self.connect()
        with srv.app.app_context():
            db=srv.d()
            db.run("DELETE FROM audit WHERE event=?",(launch.EVENT,))
            launch.publish(db)

    def new_request(self,slug,name="Alex Rivera",share="v1",match=False):
        import re,marketplace_launch as launch
        with srv.app.app_context():
            version=srv.d().run("""SELECT v.id FROM landing_page_versions v JOIN landing_pages p
                    ON p.id=v.landing_page_id WHERE p.contractor_id=? AND v.is_published=1""",
                    (launch.company_id(slug),)).fetchone()["id"]
        data=dict(name=name,email=slug+"@example.com",phone="4085550131",zip="94568" if slug=="moran" else "94027",
                  service="Roof Repair",message="Rain is coming through the garage roof",street="123 Test Lane",
                  property_city="Dublin",relationship="Owner",property_type="Single-family home",
                  timeline="Within 30 days",contact_time="Morning",consent=True,version=version,email_share=share)
        if match:
            self.assertEqual(self.public.post("/match-request",data=dict(data,agree="yes")).status_code,303)
        else:
            self.assertEqual(self.public.post("/roofing/"+slug,json=data).status_code,201)
        lead=self.admin.get("/api/leads").json[0]
        self.assertEqual(lead["contractor_id"],launch.company_id(slug))
        path="/api/leads/"+lead["id"]
        ref=lead["verification_ref"]
        self.assertEqual(self.admin.patch(path,headers=self.headers,json=dict(previous="New",status="Qualified")).status_code,409)
        from test_showcase import provider
        with patch("contact_check.enabled",return_value=True),patch("contact_check.verify_request",side_effect=provider):
            self.assertEqual(self.public.post("/quote-code",json=dict(ref=ref,action="start")).json["channel"],"sms")
            code="777777"
            self.assertTrue(self.public.post("/quote-code",json=dict(ref=ref,action="check",code=code)).json["done"])
        return path

    def test_listing_delivery(self):
        self.prepare_listings()
        for slug,dest in (("moran","moranroofer@gmail.com"),("abrc","customerservice@betterroofingco.com")):
            path=self.new_request(slug,match=slug=="abrc")
            self.assertEqual(self.admin.get("/api/leads").json[0]["contractor_inbox"],dest)
            self.assertEqual(self.qualify(path),"Qualified")
            self.drain()
            self.qualify(path,"Qualified")
            self.drain()
            self.assertEqual(self.admin.get(path+"/drafts").json["automation"],{"gmail":"Accepted","contractor_gmail":"Accepted"})
            self.assertEqual(len(self.mail),2)
            contractor,home=sorted(self.mail,key=lambda m:str(m["To"])!=dest)
            self.assertEqual(contractor["To"],dest)
            self.assertIn("4085550131",contractor.get_content())
            self.assertIn("Alex Rivera",contractor.get_content())
            self.assertNotIn("123 Test Lane",contractor.get_content())
            self.assertEqual(home["To"],slug+"@example.com")
            self.assertNotIn("[Demo]",home["Subject"])
            self.mail.clear()
        self.resend.assert_not_called()

    def test_old_and_demo_blocked(self):
        self.prepare_listings()
        for path in [self.new_request("abrc",share=""),self.new_request("moran",name="Khadija Test")]:
            self.qualify(path)
            self.drain()
        self.assertEqual(len(self.mail),2)
        self.assertTrue(all("[Demo]" in m["Subject"] for m in self.mail))

    def test_recipient_changed(self):
        self.prepare_listings()
        path=self.new_request("moran")
        self.qualify(path)
        with srv.app.app_context():
            db=srv.d()
            db.run("UPDATE contractors SET notification_emails='changed@example.com' WHERE slug='moran'")
            db.commit()
        self.drain()
        self.assertFalse(self.mail)
        self.assertEqual(self.admin.get(path+"/drafts").json["automation"]["contractor_gmail"],"Skipped")

class MailboxHeaderTests(unittest.TestCase):
    @patch("gmail_sender.exchange",return_value={"access_token":"mock"})
    @patch("gmail_sender.google",return_value={"id":"mock"})
    def test_domain_headers(self,google,exchange):
        client="rooferskhadija@gmail.com"
        mailbox="hello@onecallonepro.com"
        other="other@example.test"
        for mode,account,sender,reply in [
            ("",client,client,None),("reply",client,client,mailbox),
            ("verified-alias",client,mailbox,mailbox),
            ("verified-alias",other,other,None),("unknown",client,client,None)]:
            with patch.dict(os.environ,ONECALL_MAILBOX_MODE=mode):
                gm.send(dict(email=account,refresh="mock"),"recipient@example.com",
                        dict(subject="Mailbox test",body="No external delivery."))
            raw=json.loads(google.call_args.args[2])["raw"]
            msg=BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw))
            self.assertEqual(msg["From"].addresses[0].addr_spec,sender)
            self.assertEqual(msg["Reply-To"].addresses[0].addr_spec if msg["Reply-To"] else None,reply)
