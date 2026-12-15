import hashlib
import base64
import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from cryptography.fernet import Fernet
import test_delivery
import jobber_auth as auth


class OAuthTests(unittest.TestCase):
    change=test_delivery.DeliveryTests.change
    quote=test_delivery.DeliveryTests.quote
    qualify=test_delivery.DeliveryTests.qualify

    def setUp(self):
        test_delivery.DeliveryTests.setUp(self)
        self.app=test_delivery.fixtures.srv
        self.url="/api/contractors/"+self.cid+"/jobber-connect"
        env=patch.dict(os.environ,KHADIJA_JOBBER="1",KHADIJA_JOBBER_OAUTH="1",
            JOBBER_CLIENT_ID="example",JOBBER_CLIENT_SECRET="secret",JOBBER_VERSION="2026-01-01",
            JOBBER_ENCRYPTION_KEY=Fernet.generate_key().decode(),
            KHADIJA_PUBLIC_ORIGIN="https://example.test",JOBBER_ACCOUNTS=json.dumps({self.cid:"expected"}))
        env.start()
        self.addCleanup(env.stop)

    def start(self):
        r=self.admin.post(self.url,json={},headers=self.headers)
        self.assertEqual(r.status_code,200)
        return {k:v[0] for k,v in parse_qs(urlsplit(r.json["url"]).query).items()}

    def test_scoping(self):
        self.assertEqual(self.public.post(self.url).status_code,401)
        self.assertEqual(self.admin.post(self.url).status_code,403)
        self.assertEqual(self.admin.post(auth.CALLBACK,json={"state":"invalid","code":"bad"}).status_code,403)
        self.assertNotIn("secret",self.public.get(auth.CALLBACK+"?code=secret").text)

    @patch("jobber.graphql")
    @patch("jobber_auth.exchange")
    def test_flow(self,exchange,graphql):
        with self.app.app.app_context():
            if not self.app.d().pg:
                self.assertEqual(self.admin.post(self.url,json={},headers=self.headers).status_code,403)
                return
        def finish(params):
            return self.admin.post(auth.CALLBACK,json={"code":"demo","state":params["state"]})
        expired=self.start()
        with self.app.app.app_context():
            db=self.app.d()
            db.run("UPDATE jobber_pending SET expires=0")
            db.commit()
        self.assertEqual(finish(expired).status_code,403)
        exchange.assert_not_called()
        exchange.return_value=dict(access_token="dummy-access",refresh_token="dummy-refresh",expires_in=1)
        graphql.return_value={"account":{"id":"wrong"}}
        self.assertEqual(finish(self.start()).status_code,409)
        graphql.return_value={"account":{"id":"expected"}}
        params=self.start()
        self.assertEqual(finish(params).status_code,200)
        verifier=exchange.call_args.kwargs["code_verifier"]
        self.assertEqual(params["code_challenge"],base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="))
        self.assertEqual(finish(params).status_code,403)
        exchange.return_value=dict(access_token="replacement",refresh_token="rotated")
        with self.app.app.app_context():
            db=self.app.d()
            self.assertEqual(auth.access(db,self.cid)["access_token"],"replacement")
            self.assertEqual(auth.access(db,self.cid)["refresh_token"],"rotated")
            self.assertNotIn("replacement",db.run("SELECT encrypted FROM jobber_connection").fetchone()["encrypted"])
        self.assertEqual(exchange.call_args.kwargs["refresh_token"],"dummy-refresh")
        path=self.quote("Alex Example")
        self.qualify(path)
        action=self.admin.get(path+"/drafts").json["actions"]["jobber"]
        self.assertEqual(action["account"],"expected")
        self.assertNotIn("rotated",str(action))
        self.assertEqual(self.admin.post(self.url,json={"disconnect":True},headers=self.headers).status_code,200)
        self.assertNotIn("jobber",self.admin.get(path+"/drafts").json["actions"])
