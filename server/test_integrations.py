import json
import os
import unittest
from unittest.mock import patch
import channels
import jobber
import test_delivery


class IntegrationTests(unittest.TestCase):
    setUp=test_delivery.DeliveryTests.setUp
    change=test_delivery.DeliveryTests.change
    quote=test_delivery.DeliveryTests.quote
    qualify=test_delivery.DeliveryTests.qualify

    @patch("jobber.graphql")
    def test_wrong_account(self,graphql):
        graphql.return_value={"account":{"id":"other"}}
        with patch.dict(os.environ,JOBBER_VERSION="2026-01-01",JOBBER_GRANTS=json.dumps(
                {self.cid:dict(account="test",access_token="fake")})):
            with self.assertRaises(ValueError):
                jobber.create(self.cid,dict(account="test"))
            graphql.assert_called_once()

    @patch("jobber.graphql")
    def test_jobber(self,graphql):
        path=self.quote("Casey Example")
        url=path+"/contractor/jobber"
        self.assertEqual(self.public.post(url).status_code,401)
        self.assertEqual(self.admin.post(url,headers=self.headers).status_code,403)
        def actions():
            return self.admin.get(path+"/drafts").json["actions"]
        with patch.dict(os.environ,KHADIJA_JOBBER="1",JOBBER_VERSION="2026-01-01",
                JOBBER_GRANTS=json.dumps({self.cid:dict(account="test",access_token="fake")})):
            self.assertNotIn("jobber",actions())
            self.qualify(path)
            with test_delivery.fixtures.srv.app.app_context():
                if not test_delivery.fixtures.srv.d().pg:
                    self.assertNotIn("jobber",actions())
                    return
            item=actions()["jobber"]
            self.assertNotIn("fake",json.dumps(item))
            self.assertEqual(self.admin.post(url,json=item).status_code,403)
            self.assertEqual(self.admin.post(url,json=dict(item,email="other"),headers=self.headers).status_code,409)
            graphql.side_effect=[dict(account=dict(id="test")),dict(clientCreate=dict(
                client=dict(id="clientid"),userErrors=[]))]
            self.assertEqual(self.admin.post(url,json=item,headers=self.headers).status_code,200)
            self.assertEqual(self.admin.post(url,json=item,headers=self.headers).status_code,409)
            self.assertEqual(graphql.call_count,2)
            self.assertEqual(actions()["jobber"]["state"],"Client created")
            self.change(monthly_budget_cents=15000)
            another=self.quote("Casey Other")
            self.qualify(another)
            other=self.admin.get(another+"/drafts").json["actions"]["jobber"]
            self.assertEqual(self.admin.post(another+"/contractor/jobber",json=other,headers=self.headers).status_code,409)
            self.assertEqual(graphql.call_count,2)

    @patch("channels.sms",return_value="SM"+"1"*32)
    @patch("channels.message_status",return_value="Delivered")
    def test_status(self,status,sms):
        path=self.quote("Casey")
        self.qualify(path)
        url=path+"/sms-status"
        self.assertEqual(self.public.post(url).status_code,401)
        self.assertEqual(self.admin.post(url).status_code,403)
        with patch.dict(os.environ,KHADIJA_SMS="1",TWILIO_ACCOUNT_SID="test",
            TWILIO_AUTH_TOKEN="fake",TWILIO_FROM="test",
            KHADIJA_SMS_OPT_INS=json.dumps({self.cid:"+14085550100"})):
            actions=self.admin.get(path+"/drafts").json["actions"]
            with test_delivery.fixtures.srv.app.app_context():
                if not test_delivery.fixtures.srv.d().pg:
                    self.assertEqual(self.admin.post(url,headers=self.headers).status_code,403)
                    return
            self.assertEqual(self.admin.post(url,headers=self.headers).status_code,409)
            self.admin.post(path+"/contractor/sms",headers=self.headers,json=actions["sms"])
            self.assertEqual(self.admin.post(url,headers=self.headers).json["state"],"Delivered")
            sms.assert_called_once()
            status.assert_called_once()

    @patch("channels.http.client.HTTPSConnection")
    def test_fetch(self,conn):
        sid="AC"+"1"*32
        mid="SM"+"2"*32
        with patch.dict(os.environ,TWILIO_ACCOUNT_SID=sid,TWILIO_AUTH_TOKEN="fake"):
            response=conn.return_value.getresponse.return_value
            response.status=200
            response.read.return_value=json.dumps(dict(sid=mid,account_sid=sid,status="sent")).encode()
            self.assertEqual(channels.message_status(mid),"Sent")
            self.assertEqual(conn.return_value.request.call_args.args[0],"GET")
            with self.assertRaises(ValueError):
                channels.message_status("SM"+"3"*32)

    @patch("growth_review.prioritize",return_value="Authority")
    def test_growth_review(self,model):
        import growth_review
        self.assertEqual(self.public.get("/api/growth-review").status_code,401)
        self.assertIn("Authority",self.admin.get("/api/growth-review").json[self.cid]["checks"])
        model.assert_not_called()
        with test_delivery.fixtures.srv.app.app_context():
            db=test_delivery.fixtures.srv.d()
            for _ in range(2):
                self.assertEqual(growth_review.review(db,run=True)[self.cid]["priority"],"Authority")
        model.assert_called_once()
        self.assertNotIn(self.cid,str(model.call_args))
        self.assertEqual(self.admin.get("/api/growth-review").json[self.cid]["priority"],"Authority")

    @patch("channels.http.client.HTTPSConnection")
    def test_restricted_key(self,conn):
        import base64
        account="AC"+"1"*32
        key="SK"+"2"*32
        message="SM"+"3"*32
        with patch.dict(os.environ,TWILIO_ACCOUNT_SID=account,TWILIO_API_KEY_SID=key,
                        TWILIO_API_KEY_SECRET="fixture",TWILIO_AUTH_TOKEN="unused",TWILIO_FROM="+12025550100"):
            response=conn.return_value.getresponse.return_value
            response.status=201
            response.read.return_value=json.dumps(dict(sid=message,account_sid=account,status="sent")).encode()
            channels.sms("+12025550101","test")
            response.status=200
            channels.message_status(message)
            expected="Basic "+base64.b64encode((key+":fixture").encode()).decode()
            for call in conn.return_value.request.call_args_list:
                self.assertIn("/Accounts/"+account+"/",call.args[1])
                headers=call.kwargs.get("headers") or call.args[3]
                self.assertEqual(headers["Authorization"],expected)
            os.environ["TWILIO_API_KEY_SECRET"]=""
            with self.assertRaises(ValueError):
                channels.twilio_auth(account)
