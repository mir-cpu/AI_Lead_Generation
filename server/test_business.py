import unittest
from isolated_tests import srv

class BusinessTests(unittest.TestCase):
    def setUp(self):
        with srv.app.app_context():
            db=srv.d()
            for t in ('quote_review','quote_throttle','billing_ledger','quote_details','landing_page_versions','landing_pages','monthly_budgets','leads','contractors','sessions','admins'): db.run('DELETE FROM '+t)
            db.run('INSERT INTO admins(email,pw,totp) VALUES(?,?,?)',('test@example.test','unused','unused'))
            db.commit(); tok=srv.new_session(db,db.run('SELECT id FROM admins').fetchone()['id'])
        self.client=srv.app.test_client(); self.client.set_cookie('sid',tok)
        self.headers={'X-CSRF-Token':self.client.get('/api/me').json['csrf']}
        self.data = dict(
            name='Test Roofing',
            slug='test-roofing',
            license='123456',
            contact_email='contact@example.com',
            contact_phone='408-555-0100',
            website_url='https://example.com',
            services='Roof Repair, Roof Replacement',
            service_areas='94550, 95112',
            notification_emails='leads@example.com',
            monthly_budget_cents=50000,
            lead_price_cents=5000
        )
    def create(self): return self.client.post('/api/contractors',json=self.data,headers=self.headers)
    def test_auth(self): self.assertEqual(srv.app.test_client().get('/api/contractors').status_code,401)
    def test_csrf(self): self.assertEqual(self.client.post('/api/contractors',json=self.data).status_code,403)
    def test_persistence(self):
        r=self.create(); self.assertEqual(r.status_code,201); cid=r.json['id']; self.assertEqual(r.json['status'],'paused')
        self.assertEqual(self.client.patch('/api/contractors/'+cid,json={'monthly_budget_cents':60000},headers=self.headers).status_code,200)
        self.assertEqual(self.client.get('/api/contractors/'+cid).json['monthly_budget_cents'],60000)
        self.assertEqual(self.client.get('/api/dashboard').json['contractors'][0]['spent_cents'],0)
    def test_duplicate(self): self.create(); self.assertEqual(self.create().status_code,409)
    def test_invalid(self): self.data['lead_price_cents']=0; self.assertEqual(self.create().status_code,400)
    def test_missing(self): self.assertEqual(self.client.get('/api/contractors/missing').status_code,404)


    def test_configuration_defaults(self):

        r = self.create()
        self.assertEqual(r.status_code, 201)

        defaults = dict(
            logo_url='',
            primary_color='#0f2a4a',
            secondary_color='#c9962b',
            tagline='',
            status='paused'
        )

        for k, v in defaults.items():
            self.assertEqual(r.json[k], v)
    def test_configuration_update(self):
        r = self.create()
        self.assertEqual(r.status_code, 201)
        path = '/api/contractors/' + r.json['id']
        updates = dict(primary_color='#800000', contact_phone='408-555-0102', contact_email='updated@example.com', notification_emails='new@example.com')
        self.assertEqual(self.client.patch(path, json=updates, headers=self.headers).status_code, 200)
        saved = self.client.get(path).json
        for k, v in updates.items():
            self.assertEqual(saved[k], v)
        self.assertEqual(saved['name'], self.data['name'])

    def test_configuration_invalid(self):
        for k, v in [('primary_color','red'), ('secondary_color','#XYZ123'), ('logo_url','http://example.com/logo.png'), ('website_url','javascript:alert(1)'), ('contact_email','invalid'), ('contact_phone','abcdefghijk'), ('notification_emails','invalid'), ('notification_emails','valid@example.com, invalid')]:
            with self.subTest(field=k, value=v):
                self.assertEqual(self.client.post('/api/contractors', json={**self.data, k:v}, headers=self.headers).status_code, 400)

    def test_configuration_isolation(self):
        first = self.create()
        self.assertEqual(first.status_code, 201)
        self.data.update(name='Second Roofing', slug='second-roofing', primary_color='#006400')
        second = self.create()
        self.assertEqual(second.status_code, 201)
        self.assertEqual(self.client.patch('/api/contractors/' + second.json['id'], json={'primary_color':'#800000','status':'inactive'}, headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get('/api/contractors/' + first.json['id']).json, first.json)
    def test_required_fields_missing(self):
        required = (
            'name', 'slug', 'license',
            'contact_email', 'contact_phone',
            'website_url', 'services',
            'service_areas', 'notification_emails',
            'monthly_budget_cents', 'lead_price_cents'
        )

        for field in required:
            with self.subTest(field=field):
                payload = self.data.copy()
                del payload[field]

                r = self.client.post(
                    '/api/contractors',
                    json=payload,
                    headers=self.headers
                )

                self.assertEqual(r.status_code, 400)

    def test_required_fields_blank(self):
        required = (
            'name', 'slug', 'license',
            'contact_email', 'contact_phone',
            'website_url', 'services',
            'service_areas', 'notification_emails'
        )

        for field in required:
            for value in ('', '   '):
                with self.subTest(field=field, value=value):
                    payload = {
                        **self.data,
                        field: value
                    }

                    r = self.client.post(
                        '/api/contractors',
                        json=payload,
                        headers=self.headers
                    )

                    self.assertEqual(r.status_code, 400)

    def test_invalid_zip_codes(self):
        invalid_values = (
            '1234',
            '123456',
            'ABCDE',
            '94550, invalid',
            '94550,'
        )

        for value in invalid_values:
            with self.subTest(zip_codes=value):
                r = self.client.post(
                    '/api/contractors',
                    json={
                        **self.data,
                        'service_areas': value
                    },
                    headers=self.headers
                )

                self.assertEqual(r.status_code, 400)

    def test_required_fields_update(self):
        r = self.create()
        self.assertEqual(r.status_code, 201)

        path = '/api/contractors/' + r.json['id']

        response = self.client.patch(
            path,
            json={'contact_email': ''},
            headers=self.headers
        )

        self.assertEqual(response.status_code, 400)

        saved = self.client.get(path).json

        self.assertEqual(
            saved['contact_email'],
            self.data['contact_email']
        )
    def test_configuration_persistence(self):
        config = dict(
            logo_url='https://example.com/logo.png',
            primary_color='#123456',
            secondary_color='#abcdef',
            contact_phone='408-555-0100',
            contact_email='contact@example.com',
            website_url='https://example.com',
            notification_emails='leads@example.com, admin@example.com'
        )

        self.data.update(config)

        r = self.create()
        self.assertEqual(r.status_code, 201)

        saved = self.client.get(
            '/api/contractors/' + r.json['id']
        )

        self.assertEqual(saved.status_code, 200)

        for k, v in config.items():
            self.assertEqual(saved.json[k], v)
if __name__=='__main__': unittest.main(verbosity=2)
