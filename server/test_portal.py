import re
import unittest
import test_delivery as td


class PortalTests(unittest.TestCase):
    def setUp(self):
        f = self.f = td.DeliveryTests('test_drafts_and_permissions')
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.client = td.fixtures.srv.app.test_client()
        self.access = '/api/contractors/'+f.cid+'/portal'

    def issue(self):
        return self.f.admin.post(self.access,json={'action':'issue'},headers=self.f.headers).json['code']

    def enter(self,code):
        return self.client.post('/portal/sign-in',data={'code':code},headers={'X-Portal':'login'})

    def test_directory(self):
        def search(z='94550',s='Roof Repair'):
            return self.client.get('/find-roofers',query_string={'zip':z,'service':s}).data
        self.assertIn(b'/roofing/test-roofing',search())
        self.assertNotIn(b'contact@example.com',search())
        self.assertNotIn(b'Test Roofing',search('11111'))
        self.assertNotIn(b'Test Roofing',search(s='Plumbing'))
        self.f.change(service_areas='95112')
        self.assertNotIn(b'Test Roofing',search())
        self.f.change(status='paused')
        self.assertNotIn(b'Test Roofing',search('95112'))

    def test_session(self):
        self.assertEqual(self.client.post(self.access).status_code,401)
        self.assertEqual(self.f.admin.post(self.access).status_code,403)
        code = self.issue()
        self.assertEqual(self.enter(code).status_code,200)
        self.assertEqual(self.enter(code).status_code,401)
        self.assertEqual(self.client.get('/api/me').status_code,401)
        self.assertIn(b'Test Roofing',self.client.get('/portal').data)
        self.f.admin.post(self.access,json={'action':'revoke'},headers=self.f.headers)
        self.assertNotIn(b'Test Roofing',self.client.get('/portal').data)

    def test_budget_and_followup(self):
        f=self.f
        path=f.quote('Approved Example')
        self.enter(self.issue())
        page=lambda:self.client.get('/portal').data
        self.assertNotIn(b'Approved Example',page())
        f.qualify(path)
        held=f.quote('Held Example')
        self.assertEqual(f.qualify(held),'Budget hold')
        html=page()
        self.assertNotIn(b'Held Example',html)
        self.assertIn(b'Approved Example',html)
        csrf=re.search(b'name="csrf" value="([^"]+)"',html)[1].decode()
        data={'lead':path.split('/')[-1],'stage':'Won'}
        self.assertEqual(self.client.post('/portal',data=data).status_code,403)
        data['csrf']=csrf
        self.assertEqual(self.client.post('/portal',data=data).status_code,303)
        self.assertIn(b'selected>Won',page())
        data['lead']=held.split('/')[-1]
        self.assertEqual(self.client.post('/portal',data=data).status_code,404)
        self.client.post('/portal',data={'csrf':csrf,'logout':'1'})
        self.assertNotIn(b'Approved Example',page())

    def test_other_contractor_and_pause(self):
        path=self.f.quote('Private Example')
        self.f.qualify(path)
        self.enter(self.issue())
        admin=self.f.admin
        headers=self.f.headers
        created=admin.post('/api/contractors',headers=headers,json=dict(
            name='Other Roofing',slug='other',license='234',services='Roof Repair',
            contact_email='other@example.com',contact_phone='408-555-0101',
            website_url='https://example.org',service_areas='94550',
            notification_emails='other@example.com',monthly_budget_cents=50000,lead_price_cents=5000))
        endpoint='/api/contractors/'+created.json['id']
        admin.patch(endpoint,headers=headers,json={'status':'active'})
        self.access=endpoint+'/portal'
        self.assertEqual(self.enter(self.issue()).status_code,200)
        html=self.client.get('/portal').data
        self.assertIn(b'Other Roofing',html)
        self.assertNotIn(b'Private Example',html)
        csrf=re.search(b'name="csrf" value="([^"]+)"',html)[1].decode()
        self.assertEqual(self.client.post('/portal',data={'csrf':csrf,'stage':'Won',
            'lead':path.split('/')[-1]}).status_code,404)
        for state in ('paused','active'):
            admin.patch(endpoint,headers=headers,json={'status':state})
        self.assertNotIn(b'Other Roofing',self.client.get('/portal').data)

    def test_marketplace_and_admin_entry(self):
        for browser in (self.f.admin, self.client):
            home=browser.get('/')
            self.assertEqual(home.status_code,200)
            self.assertIn(b'Find a roofer',home.data)
            self.assertNotIn(b'Sign out',home.data)
        self.assertEqual(self.client.get('/admin').location,'/login')
        self.assertIn(b'Sign out',self.f.admin.get('/admin').data)
        self.assertIn(b'Contractor workspace',self.client.get('/portal').data)
        html=self.client.get('/find-roofers?zip=94550&service=Roof+Repair').text
        import html as markup
        href=markup.unescape(re.search(r'href="(/roofing/test-roofing[^"]*)"',html)[1])
        page=self.client.get(href).text
        self.assertIn('id="zip" value="94550"',page)
        self.assertIn('<option selected>Roof Repair</option>',page)
        self.assertIn('Back to roofers',page)
        bad=self.client.get('/roofing/test-roofing?zip=12345&service=Unknown').text
        self.assertNotIn('value="12345"',bad)
        self.assertNotIn('selected>Unknown',bad)
