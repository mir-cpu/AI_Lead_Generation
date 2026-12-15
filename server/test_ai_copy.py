import json
import unittest
from unittest.mock import patch
import ai_copy
import test_business as fixtures


class CopyTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.BusinessTests()
        self.f.setUp()
        self.cid=self.f.create().json["id"]
        self.copy=dict(headline="Does your roof need attention?",subheadline="Tell us about your project.",
                       cta="Request a Quote",seo="Explore your roofing options.")
        ai_copy.REQUESTS.clear()
        self.addCleanup(ai_copy.REQUESTS.clear)

    def generate(self, **opts):
        return self.f.client.post("/api/landing-pages/generate",headers=self.f.headers,
            json=dict(contractor_id=self.cid,mode="local_ai",**opts))

    @patch("ai_copy.local_copy")
    def test_ai_preview(self,provider):
        provider.return_value=dict(response=json.dumps(self.copy),eval_count=60,prompt_eval_count=120)
        page=self.generate().json
        provider.assert_called_once_with(["repair","replacement"],"friendly")
        self.assertEqual(page["generation"]["method"],"local_ai")
        self.assertEqual(page["generation"]["tokens"],180)
        preview=self.f.client.get(page["preview_url"]).data
        self.assertIn(b"Does your roof",preview)
        self.assertIn(b"123456",preview)
        self.assertEqual(self.f.client.get(page["public_url"]).status_code,404)

    @patch("ai_copy.local_copy")
    def test_invalid_claims(self,provider):
        for data in [dict(self.copy,headline="Free guaranteed roofing?"),
                     dict(self.copy,headline="<script>roof?</script>"),dict(self.copy,license="wrong")]:
            provider.return_value=dict(response=json.dumps(data))
            self.assertEqual(self.generate().json["generation"]["method"],"fallback")

    @patch("ai_copy.local_copy")
    def test_seo_fallback(self,provider):
        provider.return_value=dict(response=json.dumps(dict(self.copy,seo="Free estimate today!")))
        page=self.generate().json
        self.assertEqual(page["generation"]["template_fields"],["seo"])
        self.assertNotIn(b"Free estimate",self.f.client.get(page["preview_url"]).data)

    @patch("ai_copy.local_copy",side_effect=TimeoutError)
    def test_timeout_and_rate_cap(self,provider):
        for _ in range(6):
            self.assertEqual(self.generate().json["generation"]["method"],"fallback")
        self.assertEqual(provider.call_count,5)

    @patch("ai_copy.local_copy")
    def test_unknown_style(self,provider):
        self.assertEqual(self.generate(tone="other").status_code,400)
        provider.assert_not_called()

    @patch("ai_copy.local_copy")
    def test_unverified_offers(self, provider):
        for headline in ("Free roof repair?", "A decade of roofing?", "Years of roofing?"):
            provider.return_value=dict(response=json.dumps(dict(self.copy,headline=headline)))
            self.assertEqual(self.generate().json["generation"]["method"],"fallback")

    @patch("ai_copy.http.client.HTTPSConnection")
    def test_hosted(self,client):
        self.assertEqual(self.f.client.post("/api/landing-pages/generate",headers=self.f.headers,
            json=dict(contractor_id=self.cid,mode="hosted_ai")).status_code,403)
        client.assert_not_called()
        with patch.dict("os.environ",{"KHADIJA_HOSTED_AI":"1","OPENAI_API_KEY":"fake"}):
            def request():
                return self.f.client.post("/api/landing-pages/generate",headers=self.f.headers,
                    json=dict(contractor_id=self.cid,mode="hosted_ai")).json["generation"]
            res=client.return_value.getresponse.return_value
            res.status=200
            res.read.return_value=json.dumps(dict(choices=[dict(finish_reason="stop",
                message=dict(content=json.dumps(self.copy)))],usage=dict(total_tokens=45))).encode()
            self.assertEqual(request()["method"],"hosted_ai")
            payload=json.loads(client.return_value.request.call_args.args[2])
            self.assertNotIn(self.f.data["name"],str(payload))
            self.assertFalse(payload["store"])
            res.status=429
            self.assertEqual(request()["method"],"fallback")
