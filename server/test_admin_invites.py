import base64
import email
import json
import os
import time
import unittest
from email.policy import default
from unittest.mock import patch
from cryptography.fernet import Fernet
from test_auth import srv, sql, SECRET, EMAIL, PW, TEST_HASH, login
import gmail_sender as mail

OWNER="onecallonepro@gmail.com"
NEW="invitee@example.org"
PATH="/admin/invitations"
URL="/admin/activate"


class InviteTest(unittest.TestCase):
    def setUp(self):
        for table in ("admin_invites","sessions","login_attempts","admins","gmail_authorization"):
            sql("DELETE FROM "+table)
        self.enterContext(patch.dict(os.environ,GMAIL_ENCRYPTION_KEY=Fernet.generate_key().decode()))
        sql("INSERT INTO admins(email,pw,totp) VALUES(?,?,?)",(EMAIL,TEST_HASH,SECRET))
        sql("INSERT INTO gmail_authorization VALUES('sender',?,?,0,'active')",
            (mail.seal(dict(email=OWNER,refresh="test")),OWNER))
        self.enterContext(patch.object(mail,"exchange",return_value={"access_token":"dummy"}))
        self.google=self.enterContext(patch.object(mail,"google",return_value={"id":"fake"}))
        self.staff=srv.app.test_client()
        self.client=srv.app.test_client()
        self.step=int(time.time()/30)
        self.assertEqual(login(self.staff,cd=srv.totp_at(SECRET,self.step-1)).status_code,200)
        self.headers={"X-CSRF-Token":self.staff.get("/api/me").json["csrf"]}

    def issue(self,action="send",addr=NEW):
        code=srv.totp_at(SECRET,self.step)
        self.step+=1
        return self.staff.post(PATH,json=dict(email=addr,code=code,action=action),headers=self.headers)

    def send(self):
        self.assertEqual(self.issue().status_code,200)
        raw=json.loads(self.google.call_args.args[2])["raw"]
        msg=email.message_from_bytes(base64.urlsafe_b64decode(raw),policy=default)
        self.assertEqual(msg["To"],NEW)
        return msg.get_content().split("https://onecallonepro.com/admin/activate#")[1].split()[0]

    def test_enroll(self):
        self.assertIn(b'Admin invitations',self.staff.get("/admin").data)
        self.assertIn(b"Invite an administrator",self.staff.get(PATH).data)
        self.assertIn(b"Scan a QR code",self.client.get(URL).data)
        key=self.send()
        data=self.client.post(URL,json=dict(token=key,action="start")).json
        self.assertTrue(base64.b64decode(data["qr"]).startswith(b"\x89PNG"))
        step=int(time.time()/30)
        payload=dict(token=key,password=PW,confirm=PW,ticket=data["ticket"],code="wrong")
        self.assertEqual(self.client.post(URL,json=payload).status_code,400)
        payload["code"]=srv.totp_at(data["secret"],step)
        self.assertEqual(self.client.post(URL,json=payload).status_code,200)
        self.assertEqual(self.client.post(URL,json=payload).status_code,410)
        self.assertEqual(login(self.client,email=NEW,cd=payload["code"]).status_code,401)
        self.assertEqual(login(self.client,email=NEW,cd=srv.totp_at(data["secret"],step+1)).status_code,200)
        self.assertEqual(self.client.get("/admin").status_code,200)
        self.assertEqual(self.issue(addr=NEW).status_code,409)

    def test_revoke(self):
        key=self.send()
        self.assertEqual(self.issue("revoke").status_code,200)
        self.assertEqual(self.client.post(URL,json=dict(token=key,action="start")).status_code,410)

    def test_replace_expire(self):
        first=self.send()
        second=self.send()
        self.assertEqual(self.client.post(URL,json=dict(token=first,action="start")).status_code,410)
        sql("UPDATE admin_invites SET expires=0")
        self.assertEqual(self.client.post(URL,json=dict(token=second,action="start")).status_code,410)

    def test_denials(self):
        self.assertEqual(self.client.get(PATH).status_code,302)
        self.assertEqual(self.staff.post(PATH,json={}).status_code,403)
        self.assertEqual(self.staff.post(PATH,json=dict(email=NEW,action="send",code="bad"),headers=self.headers).status_code,403)
        self.google.side_effect=OSError()
        self.assertEqual(self.issue().status_code,503)
        self.assertIsNone(sql("SELECT digest FROM admin_invites")[0]["digest"])
