import csv
import io
import json
import unittest
from unittest.mock import patch
import test_delivery


class GrowthTests(unittest.TestCase):
    setUp=test_delivery.DeliveryTests.setUp
    change=test_delivery.DeliveryTests.change
    quote=test_delivery.DeliveryTests.quote
    qualify=test_delivery.DeliveryTests.qualify

    def test_export(self):
        lead=self.quote("=Example")
        url="/api/contractors/"+self.cid+"/jobber/"+lead.split("/")[-1]+".csv"
        self.assertEqual(self.public.get(url).status_code,401)
        self.assertEqual(self.admin.get(url).status_code,404)
        self.qualify(lead)
        self.assertEqual(self.admin.get(url.replace(self.cid,"other")).status_code,404)
        r=self.admin.get(url)
        self.assertEqual(r.status_code,200)
        rows=list(csv.DictReader(io.StringIO(r.get_data(as_text=True))))
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["Full name"],"'=Example")
        self.assertIn("Roof leak",rows[0]["Note"])
        second=self.quote("Second")
        self.assertEqual(self.qualify(second),"Budget hold")
        self.assertEqual(self.admin.get(url.replace(lead.split("/")[-1],second.split("/")[-1])).status_code,404)

    def test_tracking(self):
        url=self.page["public_url"]+"/events/"
        headers={"X-Khadija-Event":"1"}
        for event in ("view","start","phone"):
            self.assertEqual(self.public.post(url+event+"?utm_medium=cpc",headers=headers).status_code,204)
        self.assertEqual(self.public.post(url+"quote",headers=headers).status_code,400)
        self.assertEqual(self.public.post(url+"booking",headers=headers).status_code,404)
        self.quote("Alex")
        data=self.admin.get("/api/dashboard").json
        self.assertEqual(data["published"],1)
        counts=data["traffic"][self.cid]
        self.assertEqual(counts["Paid search"],dict(view=1,start=1,phone=1))
        self.assertEqual(counts["Other / untagged"]["quote"],1)

    def test_booking(self):
        for link,visible in [("javascript:void(0)",False),("https://example.test/book",True)]:
            with patch.dict("os.environ",{"KHADIJA_BOOKING_LINKS":json.dumps({self.cid:link})}):
                page=self.public.get(self.page["public_url"])
                self.assertEqual(b'id="book"' in page.data,visible)

    def test_render_origin(self):
        from marketplace_launch import HOST
        with patch("market_signals.wake"), patch.dict("os.environ",{"KHADIJA_PUBLIC_ORIGIN":"","RENDER_EXTERNAL_HOSTNAME":HOST}):
            url=self.page["public_url"]
            html=self.public.get(url+"?utm_medium=organic").text
            base="https://onecallonepro.com"
            self.assertIn('rel="canonical" href="'+base+url+'"',html)
            with patch("organic.threading.Thread"):
                for path in ("/sitemap.xml","/robots.txt","/roofing-feed.xml","/guides/","/areas/","/"):
                    response=self.public.get(path,base_url=base)
                    self.assertEqual(response.status_code,200)
                    self.assertIn(base+"/",response.text)
            self.assertIn('content="index,follow"',html)
            self.assertIn('RoofingContractor',html)
            self.assertNotIn('noindex',html)

    def test_seo(self):
        url=self.page["public_url"]
        with patch.dict("os.environ",{"KHADIJA_PUBLIC_ORIGIN":""}):
            self.assertIn(b"noindex",self.public.get(url).data)
            self.assertNotIn(url,self.public.get("/sitemap.xml").text)
        with patch.dict("os.environ",{"KHADIJA_PUBLIC_ORIGIN":"https://roof.example.test"}):
            self.assertIn("https://roof.example.test"+url,self.public.get("/sitemap.xml").text)
            self.assertIn("application/ld+json",self.public.get(url).text)
            self.change(status="paused")
            self.assertNotIn(url,self.public.get("/sitemap.xml").text)

    def test_split(self):
        url=self.page["public_url"]
        with patch.dict("os.environ",{"KHADIJA_CTA_TEST_IDS":self.cid}):
            self.assertIn("medium.set('variant'",self.public.get(url).text)
            for v in ("A","B","bad"):
                self.assertEqual(self.public.post(url+"/events/view?variant="+v,
                    headers={"X-Khadija-Event":"1"}).status_code,204)
            data=self.admin.get("/api/dashboard").json["traffic"][self.cid]
            self.assertEqual(data["Other / untagged"]["view"],3)
            self.assertEqual(len(data),3)
            self.assertEqual(data["CTA A / "+self.page["version_id"]]["view"],1)

    @patch("operations.probe",return_value=(200,1,125))
    def test_operations(self,probe):
        import operations
        import test_business
        self.assertEqual(self.public.get("/api/operations").status_code,401)
        with patch.dict("os.environ",KHADIJA_PUBLIC_ORIGIN="https://example.test",
                        JOBBER_CLIENT_SECRET="never-render-this"):
            with test_business.srv.app.app_context():
                operations.monitor(test_business.srv.d())
            r=self.admin.get("/api/operations")
            self.assertNotIn("never-render-this",r.text)
            self.assertIn(self.page["public_url"],[s["path"] for s in r.json["sites"]])
            self.assertEqual(probe.call_count,2)
