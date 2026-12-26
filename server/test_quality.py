import base64,io,unittest
from PIL import Image
from test_showcase import provider
import test_delivery as td
from unittest.mock import patch

class QualityTests(unittest.TestCase):
    change=td.DeliveryTests.change
    def setUp(self):
        td.DeliveryTests.setUp(self)
        self.data=dict(street="391 Example Street",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",name="Jordan",phone="4085550165",email="quality@example.org",service="Roof Repair",zip="94550",consent=True,version=self.page["version_id"],message="A tile above my garage has slipped and leaks during rain.")
    def post(self,**kw):
        return self.public.post(self.page["public_url"],json={**self.data,**kw})
    def lead(self):
        return self.admin.get("/api/leads").json[0]
    @patch.dict("os.environ",QUOTE_CODE_SECRET="k"*40,QUOTE_CODE_DAILY_LIMIT="10")
    @patch("contact_check.enabled",return_value=True)
    @patch("contact_check.verify_request",side_effect=provider)
    def test_quality(self,send,ready):
        for k in ("street","property_city","relationship","property_type","contact_time","timeline"):
            self.assertEqual(self.post(**{k:""}).status_code,400)
        self.assertEqual(self.post(website_confirm="bot").status_code,400)
        self.assertEqual(self.post(damage_photo="fake").status_code,400)
        img=io.BytesIO()
        Image.new("RGB",(120,120)).save(img,"PNG")
        ref=self.post(damage_photo=base64.b64encode(img.getvalue()).decode()).json["verification"]
        lead=self.lead()
        self.assertEqual(lead["quality"]["score"],80)
        path="/api/leads/"+lead["id"]
        self.assertEqual(self.public.get(path+"/roof-photo").status_code,401)
        self.assertEqual(self.admin.get(path+"/roof-photo").mimetype,"image/jpeg")
        self.assertEqual(self.admin.post(path+"/review",json={}).status_code,403)
        self.assertEqual(self.admin.post(path+"/review",headers=self.headers,json=dict(notes="Review later",reason="")).status_code,200)
        self.assertEqual(self.lead()["quality"]["notes"],"Review later")
        self.public.post("/quote-code",json=dict(ref=ref,action="start"))
        self.public.post("/quote-code",json=dict(ref=ref,action="check",code="777777"))
        self.assertEqual(self.lead()["quality"]["score"],100)
        self.assertEqual(self.post(message="asdf",street="391 Example St.").status_code,201)
        flags=self.lead()["quality"]["flags"]
        self.assertEqual(len(flags),4)
        self.assertEqual(self.post(email="qa@mailinator.com").status_code,201)
        self.assertIn("Possible disposable email",self.lead()["quality"]["flags"])
