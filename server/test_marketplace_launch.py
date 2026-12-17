import unittest
import test_business as fixtures
import marketplace_launch as launch

class MarketplaceLaunch(unittest.TestCase):
    def test_publish(self):
        f=fixtures.BusinessTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        srv=fixtures.srv
        with srv.app.app_context():
            db=srv.d()
            db.run("DELETE FROM audit WHERE event=?",(launch.EVENT,))
            launch.publish(db)
            launch.publish(db)
            self.assertEqual(db.run("SELECT COUNT(*) AS n FROM contractors").fetchone()["n"],2)
            for row in db.run("SELECT * FROM contractors"):
                self.assertEqual(row["monthly_budget_cents"],50000)
                self.assertEqual(row["lead_price_cents"],5000)
        public=srv.app.test_client()
        for area,slugs in [('94550',['abrc','moran']),('94568',['moran']),('94027',['abrc']),('10001',[])]:
            html=public.get('/find-roofers?zip='+area+'&service=Roof+Repair').text
            for slug in ('abrc','moran'):
                self.assertEqual('/roofing/'+slug in html,slug in slugs)
        for slug in ('abrc','moran'):
            url='/roofing/'+slug
            html=public.get(url+'?zip=94550&service=Roof+Repair').text
            self.assertIn('/static/roofers/'+slug+'.png',html)
            self.assertIn('selected>Roof Repair',html)
            with srv.app.app_context():
                version=srv.d().run("""SELECT v.id FROM landing_page_versions v JOIN landing_pages p
                      ON p.id=v.landing_page_id WHERE p.contractor_id=?""",(launch.company_id(slug),)).fetchone()["id"]
            response=public.post(url,json=dict(name='Example '+slug,email='test@example.com',
                phone='4085550100',zip='94550',service='Roof Repair',message='Test only',
                consent=True,version=version))
            self.assertEqual(response.status_code,201)
            with srv.app.app_context():
                row=srv.d().run("SELECT * FROM leads WHERE customer_name=?",('Example '+slug,)).fetchone()
                self.assertEqual(row["contractor_id"],launch.company_id(slug))
                self.assertTrue(launch.demo_lead(srv.d(),row["id"]))
            for kind in ('checkout','sms','jobber'):
                self.assertEqual(f.client.post('/api/leads/'+row['id']+'/contractor/'+kind,
                    headers=f.headers,json={}).status_code,403)
        with srv.app.app_context():
            db=srv.d()
            db.run("UPDATE contractors SET status='paused' WHERE slug='abrc'")
            launch.publish(db)
        self.assertEqual(public.get('/roofing/abrc').status_code,404)
