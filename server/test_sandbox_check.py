import unittest
from unittest.mock import patch
from sandbox_check import check


class SandboxChecks(unittest.TestCase):
    @patch("sandbox_check.http.client.HTTPSConnection")
    def test_block_live(self,client):
        self.assertIn("blocked",check("Stripe","sk_live_fake"))
        client.assert_not_called()

    @patch("sandbox_check.http.client.HTTPSConnection")
    def test_reads(self,client):
        res=client.return_value.getresponse.return_value
        res.status=200
        res.read.return_value=b'{"object":"list","data":[]}'
        self.assertIn("verified",check("Stripe","rk_test_fixture"))
        self.assertEqual(client.return_value.request.call_args.args[0],"GET")
        res.read.return_value=b'{"data":{"account":{"id":"fixture"}}}'
        self.assertIn("mismatch",check("Jobber","token","2026-01-01","wrong"))
        self.assertIn("verified",check("Jobber","token","2026-01-01","fixture"))
        self.assertNotIn("mutation",client.return_value.request.call_args.args[2])
