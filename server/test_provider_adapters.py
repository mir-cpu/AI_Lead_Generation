import os
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace
import live_mail, channels

@patch.dict(os.environ, dict(RESEND_API_KEY="fake", TWILIO_ACCOUNT_SID="AC"+"1"*32,
    TWILIO_AUTH_TOKEN="fake", TWILIO_FROM="+12025550100", STRIPE_SECRET_KEY="fake",
    KHADIJA_SMS_OPT_INS='{"c":"+12025550101"}'))
class ProviderTests(unittest.TestCase):
    @patch("http.client.HTTPSConnection")
    def test_resend(self, client):
        conn=client.return_value
        res=conn.getresponse.return_value
        for code,body,expected in [(200,b'{"id":"ok"}',"ok"),(403,b'{}',None),(200,b'{}',None)]:
            res.status,res.read.return_value=code,body
            self.assertEqual(live_mail.submit("{}","ref"),expected)
            self.assertEqual(conn.request.call_args.args[3]["Idempotency-Key"],"ref")
        self.assertEqual(conn.close.call_count,3)

    def test_consent(self):
        row=dict(contractor_id="c",contact_phone="202-555-0101")
        self.assertEqual(channels.recipient(row),"+12025550101")
        self.assertIsNone(channels.recipient(dict(row,contact_phone="2025550102")))
        self.assertIsNone(channels.recipient(dict(row,contractor_id="other")))

    @patch("http.client.HTTPSConnection")
    def test_sms(self,client):
        res=client.return_value.getresponse.return_value
        res.status=201
        res.read.return_value=b'{"sid":"ref"}'
        self.assertEqual(channels.sms("+12025550101","test"),"ref")
        res.status=400
        with self.assertRaises(ValueError):
            channels.sms("+12025550101","test")

    def test_checkout(self):
        stripe=Mock()
        create=stripe.checkout.Session.create
        row=dict(lead_id="l",contractor_id="c",contact_email="test@example.com",amount_cents=2500)
        with patch.dict("sys.modules",stripe=stripe):
            create.return_value=SimpleNamespace(url="https://checkout.stripe.com/test",id="sid")
            self.assertEqual(channels.checkout(row)[0],"sid")
            self.assertEqual(create.call_args.kwargs["line_items"][0]["price_data"]["unit_amount"],2500)
            create.return_value.url="https://checkout.stripe.com.example.org/"
            with self.assertRaises(ValueError):
                channels.checkout(row)
