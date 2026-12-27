import unittest
from unittest.mock import patch
import test_acquisition as fixtures
import organic


class LocalSearchTests(unittest.TestCase):
    def setUp(self):
        t = fixtures.AcquisitionTests()
        t.setUp()
        self.t = t
        self.web = t.web
        env = patch.dict("os.environ",KHADIJA_PUBLIC_ORIGIN="https://roof.example.test",RENDER_EXTERNAL_HOSTNAME="")
        env.start()
        self.addCleanup(env.stop)

    def test_google_tag(self):
        self.assertNotIn("google-site-verification",self.web.get("/").text)
        html = self.web.get("/",base_url="https://khadija-admin.onrender.com").text
        self.assertEqual(html.count("google-site-verification"),1)
        self.assertIn("google-site-verification",html.split("</head>")[0])

    def test_coverage(self):
        rules=self.web.get("/robots.txt").text.splitlines()
        for rule in ("Allow: /static/","Allow: /privacy$","Allow: /terms$","Disallow: /"):
            self.assertIn(rule,rules)
        self.assertIn("/areas/",self.web.get("/").text)
        self.assertIn("95112",self.web.get("/areas/").text)
        directory=self.web.get("/areas/").text
        self.assertIn("Bay Area Roofing Services",directory)
        self.assertIn('href="#zip-94550"',directory)
        self.assertNotIn("94551",directory)
        self.assertNotIn("Walnut Creek",directory)
        repair=self.web.get("/guides/roof-repair").text
        self.assertIn('href="/areas/livermore">Roof Repair in Livermore',repair)
        self.assertNotIn('href="/areas/pleasanton"',repair)
        city = self.web.get("/areas/livermore")
        self.assertEqual(city.status_code,200)
        self.assertIn('id="estimate"',city.text)
        self.assertIn('price per sheet',city.text)
        self.assertIn('/areas/livermore#estimate',self.web.get('/').text)
        self.assertNotIn('association approvals',city.text)
        for value in ("94550","Test Roofing","/roofing/test-roofing","/guides/roof-repair","/areas/livermore"):
            self.assertIn(value,city.text)
        for value in ("95112","94551","@example.com","monthly_budget"):
            self.assertNotIn(value,city.text)
        self.assertEqual(self.web.get("/areas/pleasanton").status_code,404)
        self.assertIn("/areas/livermore",self.web.get("/sitemap.xml").text)
        self.assertIn("Allow: /areas/",self.web.get("/robots.txt").text)
        srv=fixtures.fixtures.srv
        with srv.app.app_context():
            self.assertIn("/areas/livermore",organic.manifest(srv.d()))
        self.t.admin.patch("/api/contractors/"+self.t.cid,json=dict(status="paused"),headers=self.t.f.headers)
        self.assertEqual(self.web.get("/areas/livermore").status_code,404)
        self.assertNotIn("/areas/",self.web.get("/sitemap.xml").text)

