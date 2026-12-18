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

