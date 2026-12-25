import unittest
import test_business as fixtures

API = '/api/acquisition'


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.BusinessTests()
        self.f.setUp()
        self.admin = self.f.client
        self.web = fixtures.srv.app.test_client()
        self.data = dict(name="Demo", email="demo@example.test", phone="4085550109",
                         service="Roof Repair", zip="94550", street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",agree="yes",message="Roof leak")
        self.cid = self.add_company()

    def add_company(self):
        f = self.f
        cid = f.create().json['id']
        self.admin.patch('/api/contractors/'+cid,json=dict(status='active'),headers=f.headers)
        page = self.admin.post('/api/landing-pages/generate',json={'contractor_id':cid},headers=f.headers).json
        self.assertEqual(self.admin.post('/api/landing-pages/'+page['page_id']+'/publish',
            json={'version':page['version']},headers=f.headers).status_code,200)
        return cid

    def action(self, **body):
        return self.admin.post(API,json=body,headers=self.f.headers)

    def state(self):
        return self.admin.get(API).json

    def test_campaign(self):
        self.assertEqual(self.web.get(API).status_code,401)
        self.assertEqual(self.admin.post(API,json={}).status_code,403)
        self.assertEqual(self.web.post('/match-request',data=dict(self.data,agree='')).status_code,400)
        self.action(action='draft',area='94550',service='Roof Repair',medium='social')
        c = self.state()['campaigns'][0]
        self.assertNotIn('link',c)
        self.action(action='approve',id=c['id'])
        page = self.web.get(self.state()['campaigns'][0]['link'])
        self.assertIn(c['id'].encode(),page.data)
        for _ in range(2):
            self.assertEqual(self.web.post('/match-request',data=dict(self.data,campaign=c['id'])).location,'/match-received')
        c = self.state()['campaigns'][0]
        self.assertEqual((c['visits'],c['requests'],c['matches'],c['qualified']),(1,1,1,0))
        lead, = self.admin.get('/api/leads').json
        with fixtures.srv.app.app_context():
            db=fixtures.srv.d()
            db.run("UPDATE contact_checks SET mail_ok=1,sms_ok=1 WHERE ref=?",(lead["verification_ref"],))
            db.commit()
        self.admin.patch('/api/leads/'+lead['id'],json=dict(previous='New',status='Qualified'),headers=self.f.headers)
        self.assertEqual(self.state()['campaigns'][0]['qualified'],1)

    def test_future_coverage(self):
        self.assertEqual(self.web.post('/match-request',data=dict(self.data,zip='94551')).location,'/match-waiting')
        key = self.state()['pending'][0]['id']
        self.assertEqual(self.action(action='retry',id=key).status_code,409)
        self.f.data.update(slug='second',name='Second Roofing',license='789123',service_areas='94550, 94551')
        second = self.add_company()
        self.assertEqual(self.action(action='retry',id=key).status_code,200)
        self.assertEqual(self.action(action='retry',id=key).status_code,409)
        self.web.post('/match-request',data=self.data)
        with fixtures.srv.app.app_context():
            rows = fixtures.srv.d().run('SELECT contractor_id FROM leads').fetchall()
            self.assertCountEqual([r['contractor_id'] for r in rows],[self.cid,second])



    def test_budget_and_pause(self):
        for change in [dict(status='paused'),dict(status='active',monthly_budget_cents=5000)]:
            self.assertEqual(self.admin.patch('/api/contractors/'+self.cid,json=change,headers=self.f.headers).status_code,200)
            if change['status']=='paused':
                self.assertFalse(self.state()['opportunities'])
        self.web.post('/match-request',data=self.data)
        lead, = self.admin.get('/api/leads').json
        with fixtures.srv.app.app_context():
            db=fixtures.srv.d()
            db.run("UPDATE contact_checks SET mail_ok=1,sms_ok=1 WHERE ref=?",(lead["verification_ref"],))
            db.commit()
        self.admin.patch('/api/leads/'+lead['id'],json=dict(previous='New',status='Qualified'),headers=self.f.headers)
        self.assertFalse(self.state()['opportunities'])
        self.assertEqual(self.web.post('/match-request',data=dict(self.data,phone='4085550190')).location,'/match-waiting')
        self.action(action='remove',id=self.state()['pending'][0]['id'])
