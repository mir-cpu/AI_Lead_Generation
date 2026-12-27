import unittest, test_local_search, json, re

class BrandTests(unittest.TestCase):
    setUp = test_local_search.LocalSearchTests.setUp

    def test_asset_cache(self):
        with self.web.get('/static/market-v1.webp') as image:
            self.assertEqual(image.status_code,200)
            self.assertIn("immutable",image.headers["Cache-Control"])
            self.assertLess(len(image.data),350000)
            self.assertEqual(image.data[8:12],b'WEBP')
        for url in ('/admin','/login','/portal','/find-roofers?zip=94550'):
            with self.web.get(url) as response:
                self.assertEqual(response.headers["Cache-Control"],'no-store')

    def test_brand(self):
        for url in ('/', '/portal', '/login', '/terms', '/privacy', '/join', '/areas/livermore', '/guides/'):
            response = self.web.get(url, follow_redirects=True)
            self.addCleanup(response.close)
            self.assertEqual(response.status_code, 200, url)
            self.assertIn("One Call One Pro",response.text,url)
            self.assertNotRegex(response.text, r"(?i)\bkhadija\b",url)
        home = self.web.get('/').text
        self.assertIn('<title>One Call One Pro | Roofers in Livermore', home)
        self.assertIn('/roofing/test-roofing', home)
        schema = re.search(r'<script type="application/ld\+json">(.*?)</script>',home,re.S)
        self.assertEqual(json.loads(schema[1])['name'],'One Call One Pro')
        self.assertIn("OneCallOnePro",json.loads(schema[1])["alternateName"])
        self.assertIn('Use One Call One Pro to compare',home.split('<form')[0])
        self.assertIn('property="og:site_name" content="One Call One Pro"',home)
        self.assertIn('content="One Call One Pro helps you compare roofers',home)
        city=self.web.get("/areas/livermore").text
        self.assertIn("Compare roofing companies in Livermore",city)
        self.assertIn('href="/roofing/test-roofing"',city)
        self.assertNotIn("95112",city)
        self.assertIn("Roof repair in Livermore",city)
        self.assertIn("Livermore roof repair handoff sheet",city)
        self.assertNotIn("Pleasanton reroof handoff sheet",city)
        self.assertIn('href="#handoff"',city)
        library=self.web.get("/guides/").text
        self.assertIn('href="/areas/livermore"',library)
        self.assertNotIn("95112",library)
        self.assertIn('One Call. <em>The Right Pro.</em>',home)
        self.assertIn('Find trusted local professionals.',home)
        self.assertIn('Get quality leads. Grow your business.',self.web.get('/portal').text)
        self.assertIn('noindex',self.web.get('/find-roofers?zip=94550').text)
        self.assertIn('zip=94550',self.web.get('/areas/livermore').text)
        self.assertIn('id="compare"',self.web.get('/guides/roof-replacement').text)
        t = self.t
        t.admin.patch('/api/contractors/'+t.cid,json=dict(status='paused'),headers=t.f.headers)
        self.assertNotIn('/roofing/test-roofing',self.web.get('/').text)
