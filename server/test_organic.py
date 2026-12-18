import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
import test_acquisition as fixtures
import organic


class OrganicTests(unittest.TestCase):
    def setUp(self):
        self.t = fixtures.AcquisitionTests()
        self.t.setUp()
        self.web = self.t.web
        env = patch.dict("os.environ", KHADIJA_PUBLIC_ORIGIN="https://roof.example.test",RENDER_EXTERNAL_HOSTNAME="")
        env.start()
        self.addCleanup(env.stop)

    def test_publication(self):
        t = self.t
        t.action(action="draft",area="94550",service="Roof Repair",medium="organic")
        key = t.state()["campaigns"][0]["id"]
        pages = ["/","/roofing-feed.xml","/guides/roof-repair"]
        for path in pages:
            self.assertNotIn(key,self.web.get(path).text)
        t.action(action="approve",id=key)
        for path in pages:
            self.assertIn(key,self.web.get(path).text)
        ET.fromstring(self.web.get("/roofing-feed.xml").data)
        self.assertIn("/guides/roof-repair",self.web.get("/sitemap.xml").text)
        self.assertIn("Allow: /guides/",self.web.get("/robots.txt").text)
        t.admin.patch("/api/contractors/"+t.cid,json=dict(status="paused"),headers=t.f.headers)
        for path in pages:
            self.assertNotIn(key,self.web.get(path).text)
        self.assertEqual(self.web.get(pages[-1]).status_code,404)
        self.assertNotIn("/guides/roof-repair",self.web.get("/sitemap.xml").text)

    @patch("organic.send",return_value=202)
    def test_delivery(self,send):
        srv = fixtures.fixtures.srv
        with srv.app.app_context():
            db = srv.d()
            db.run("UPDATE search_distribution SET next_run=0,sent='{}'")
            db.commit()
            organic.notify(db)
            key,paths = send.call_args.args
            self.assertIn("/guides/roof-repair",paths)
            self.assertTrue(all("?" not in path for path in paths))
            self.assertEqual(self.web.get("/"+key+".txt").text,key)
            db.run("UPDATE search_distribution SET next_run=0")
            db.commit()
            organic.notify(db)
            send.assert_called_once()


    def test_guide_sources(self):
        t = self.t
        t.action(action="draft",area="94550",service="Roof Repair",medium="organic")
        key = t.state()["campaigns"][0]["id"]
        t.action(action="approve",id=key)
        self.assertIn("guide=roof-repair", self.web.get("/guides/roof-repair").text)
        page = self.web.get("/find-roofers",query_string=dict(zip="94550",service="Roof Repair",
                            guide="roof-repair",campaign=key))
        self.assertIn('name="guide" value="roof-repair"',page.text)
        self.assertIn('guide=roof-repair',page.text)
        self.web.post("/match-request",data=dict(t.data,guide="roof-repair",campaign=key))
        srv = fixtures.fixtures.srv
        with srv.app.app_context():
            vid = srv.d().run("SELECT id FROM landing_page_versions WHERE is_published=1").fetchone()["id"]
        data = dict(t.data,consent=True,version=vid,message="Roof leak",phone="4085550103")
        data.pop("agree")
        result = self.web.post("/roofing/test-roofing?guide=roof-repair&campaign="+key,json=data)
        self.assertEqual(result.status_code,201)
        state=t.state()
        self.assertEqual(state["campaigns"][0]["requests"],2)
        report=next(g for g in state["guides"] if g["service"]=="Roof Repair")
        self.assertEqual((report["requests"],report["assigned"]),(2,2))
