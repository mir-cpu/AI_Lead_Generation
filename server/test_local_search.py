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

    def test_local_quote_path(self):
        for path in ('/areas/', '/areas/livermore'):
            html=self.web.get(path).text
            self.assertIn('class="finder"',html)
            self.assertIn('value="94550"',html)
            self.assertIn('value="local"',html)
            self.assertNotIn('value="94551"',html)
        self.assertIn('utm_medium=local#quote-form',html)
        matches=self.web.get('/find-roofers?zip=94550&service=Roof+Repair&utm_medium=local')
        self.assertIn('utm_medium=local',matches.text)
        profile=self.web.get('/roofing/test-roofing?zip=94550&service=Roof+Repair&utm_medium=local').text
        self.assertIn('href="/areas/livermore"',profile)
        self.assertNotIn('/areas/pleasanton',profile)
        self.assertIn('id="zip" value="94550"',profile)
        self.assertIn('selected>Roof Repair',profile)
        self.assertEqual(self.web.post('/roofing/test-roofing/events/start?utm_medium=local',
            headers={'X-Khadija-Event':'1'}).status_code,204)
        traffic=self.t.admin.get('/api/dashboard').json['traffic']
        self.assertEqual(traffic[self.t.cid]['Local directory']['start'],1)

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

