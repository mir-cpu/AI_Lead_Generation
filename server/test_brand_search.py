import unittest, test_local_search, json, re

class BrandTests(unittest.TestCase):
    setUp = test_local_search.LocalSearchTests.setUp

    def test_brand(self):
        home = self.web.get('/').text
        self.assertIn('<title>OneCallOnePro Roofing Marketplace', home)
        self.assertIn('/roofing/test-roofing', home)
        schema = re.search(r'<script type="application/ld\+json">(.*?)</script>',home,re.S)
        self.assertEqual(json.loads(schema[1])['name'],'OneCallOnePro')
        self.assertIn('One Call. <em>The Right Pro.</em>',home)
        self.assertIn('Find trusted local professionals.',home)
        self.assertIn('Get quality leads. Grow your business.',self.web.get('/portal').text)
        self.assertIn('noindex',self.web.get('/find-roofers?zip=94550').text)
        self.assertIn('zip=94550',self.web.get('/areas/livermore').text)
        self.assertIn('id="compare"',self.web.get('/guides/roof-replacement').text)
        t = self.t
        t.admin.patch('/api/contractors/'+t.cid,json=dict(status='paused'),headers=t.f.headers)
        self.assertNotIn('/roofing/test-roofing',self.web.get('/').text)
