from unittest import TestCase
from unittest.mock import patch
import test_acquisition as fixtures
import organic


class ContentTests(TestCase):
    def setUp(self):
        self.t = fixtures.AcquisitionTests()
        self.t.setUp()
        srv = fixtures.fixtures.srv
        with srv.app.app_context():
            db = srv.d()
            db.run("DELETE FROM guide_approvals")
            db.run("DELETE FROM guide_views")
            db.commit()
        env = patch.dict("os.environ", KHADIJA_PUBLIC_ORIGIN="https://roof.example.test",RENDER_EXTERNAL_HOSTNAME="")
        env.start()
        self.addCleanup(env.stop)

    def test_review(self):
        t = self.t
        url = "/guides/roof-repair"
        t.web.get(url)
        faq = t.state()["faqs"][0]
        self.assertEqual(faq["slug"],"roof-repair")
        q = faq["question"]
        self.assertNotIn(q,t.web.get(url).text)
        self.assertNotIn(q,t.web.get("/roofing-feed.xml").text)
        data = dict(action="publish_faq",id=faq["slug"],revision=faq["revision"])
        self.assertEqual(t.web.post(fixtures.API,json=data).status_code,401)
        self.assertEqual(t.admin.post(fixtures.API,json=data).status_code,403)
        self.assertEqual(t.action(**dict(data,revision="old")).status_code,409)
        srv=fixtures.fixtures.srv
        with srv.app.app_context():
            before = organic.manifest(srv.d())[url]
        self.assertEqual(t.action(**data).status_code,200)
        self.assertIn(q,t.web.get(url).text)
        self.assertIn(q,t.web.get("/roofing-feed.xml").text)
        with srv.app.app_context():
            self.assertNotEqual(before,organic.manifest(srv.d())[url])
        self.assertEqual(t.action(**dict(data,action="withdraw_faq")).status_code,200)
        self.assertNotIn(q,t.web.get(url).text)

    def test_coverage_changes(self):
        t = self.t
        faq = next(x for x in t.state()["faqs"] if x["slug"]=="roof-repair")
        self.assertIn("/areas/livermore",t.web.get("/").text)
        data = dict(action="publish_faq",id=faq["slug"],revision=faq["revision"])
        self.assertEqual(t.action(**data).status_code,200)
        t.admin.patch("/api/contractors/"+t.cid,json=dict(service_areas="95112"),headers=t.f.headers)
        self.assertNotIn(faq["question"],t.web.get("/guides/roof-repair").text)
        self.assertNotIn("/areas/livermore",t.web.get("/").text)
        self.assertEqual(t.action(**data).status_code,409)


