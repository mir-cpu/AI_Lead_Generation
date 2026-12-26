import io
import unittest
from unittest.mock import patch
from PIL import Image
import test_delivery
import test_acquisition

def provider(endpoint,fields,phone):
    assert phone==fields.get("To",phone)
    return dict(status="approved" if fields.get("Code")=="777777" else "pending",sid="VE"+"a"*32)

class ShowcaseTests(unittest.TestCase):
    setUp=test_delivery.DeliveryTests.setUp
    change=test_delivery.DeliveryTests.change

    @patch.dict('os.environ',QUOTE_CODE_SECRET='k'*40,QUOTE_CODE_DAILY_LIMIT='10')
    @patch('contact_check.enabled',return_value=True)
    @patch('contact_check.verify_request',side_effect=provider)
    def test_lockout(self,notify,enabled):
        data=dict(name="Alex",email="sample@example.com",phone="4085550131",zip="94550",
                  service="Roof Repair",message="Leak",street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",consent=True,version=self.page["version_id"])
        ref=self.public.post(self.page["public_url"],json=data).json['verification']
        self.public.post('/quote-code',json=dict(action="start",ref=ref))
        real="777777"
        bad="111111" if real!="111111" else "222222"
        for value in [bad]*5+[real]:
            self.assertEqual(self.public.post('/quote-code',json=dict(action="check",ref=ref,code=value)).status_code,400)
        self.assertEqual(self.admin.get('/api/leads').json[0]['mail_ok'],0)

    @patch("contact_check.enabled",return_value=True)
    @patch("contact_check.verify_request",side_effect=provider)
    def test_budget(self,send,enabled):
        import hashlib,time
        from isolated_tests import srv
        data=dict(name="Alex",email="sample@example.com",phone="4085550131",zip="94550",
                  service="Roof Repair",message="Leak",street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",consent=True,version=self.page["version_id"])
        ref=self.public.post(self.page["public_url"],json=data).json["verification"]
        with srv.app.app_context():
            db=srv.d()
            k=hashlib.sha256(f"verify:sms:global:{int(time.time()//86400)}".encode()).hexdigest()
            db.run("INSERT INTO quote_throttle(bucket,expires,hits) VALUES(?,?,25)",(k,time.time()+86400))
            db.run("UPDATE contact_checks SET mail_ok=1 WHERE ref=?",(ref,))
            db.commit()
        lead=self.admin.get("/api/leads").json[0]
        self.assertEqual(self.admin.patch("/api/leads/"+lead["id"],headers=self.headers,json=dict(status="Qualified",previous="New")).status_code,409)
        self.assertEqual(self.public.post("/quote-code",json=dict(action="start",ref=ref)).status_code,429)
        send.assert_not_called()

    def test_images(self):
        url='/api/landing-pages/images/'+self.cid
        buf=io.BytesIO()
        Image.effect_noise((600,600),30).save(buf,'JPEG')
        photo=buf.getvalue()
        self.assertGreater(len(photo),4096)
        def post(client,data,headers):
            return client.post(url,data=data,content_type='image/jpeg',headers=headers)
        self.assertEqual(post(self.public,photo,{}).status_code,401)
        self.assertEqual(post(self.admin,photo,{}).status_code,403)
        self.assertEqual(post(self.admin,b'bad',self.headers).status_code,400)
        pid=post(self.admin,photo,self.headers).json['id']
        path='/project-photo/'+pid
        self.assertEqual(self.public.get(path).status_code,404)
        self.assertEqual(self.admin.get(path).mimetype,'image/jpeg')
        item=dict(id=pid,caption='Livermore <script>roof</script>')
        data=dict(contractor_id=self.cid,showcase=dict(title="Our local team",layout="portfolio",projects=[item]))
        r=self.admin.post('/api/landing-pages/generate',json=data,headers=self.headers)
        page=r.json
        self.assertIn('Our local team',self.admin.get(page['preview_url']).text)
        self.assertNotIn('Our local team',self.public.get(page['public_url']).text)
        self.assertEqual(self.admin.post('/api/landing-pages/'+page['page_id']+'/publish',headers=self.headers,json=dict(version=page['version'])).status_code,200)
        self.assertEqual(self.public.get(path).status_code,200)
        self.assertIn('&lt;script&gt;',self.public.get(page['public_url']).text)
        item['id']='nonexistent'
        self.assertEqual(self.admin.post('/api/landing-pages/generate',json=data,headers=self.headers).status_code,400)
        self.change(status='paused')
        self.assertEqual(self.public.get(path).status_code,404)

    @patch.dict('os.environ',QUOTE_CODE_SECRET='x'*40,QUOTE_CODE_DAILY_LIMIT='8')
    @patch('contact_check.verify_request',side_effect=provider)
    def test_codes(self,notify):
        data=dict(name="Taylor",email="sample@example.com",phone="4085550131",zip="94550",
                  service="Roof Repair",street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",consent=True,version=self.page["version_id"])
        url=self.page["public_url"]
        self.assertEqual(self.public.post(url,json=data).status_code,400)
        data['message']='Roof damage'
        ref=self.public.post(url,json=data).json['verification']
        lead=self.admin.get('/api/leads').json[0]
        def qualify():
            return self.admin.patch('/api/leads/'+lead['id'],headers=self.headers,json=dict(status='Qualified',previous='New'))
        def challenge(action='start',code=''):
            return self.public.post('/quote-code',json=dict(action=action,ref=ref,code=code))
        self.assertEqual(qualify().status_code,409)
        with patch('contact_check.enabled',return_value=False):
            self.assertEqual(challenge().status_code,503)
            notify.assert_not_called()
        with patch('contact_check.enabled',return_value=True):
            self.assertFalse(challenge('status').json['waiting'])
            notify.assert_not_called()
            channel='sms'
            self.assertEqual(challenge().json['channel'],channel)
            self.assertEqual(challenge('resend').status_code,429)
            code="777777"
            self.assertEqual(challenge('check','000001' if code=='000000' else '000000').status_code,400)
            self.assertEqual(qualify().status_code,409)
            self.assertTrue(challenge('check',code).json['done'])
            self.assertTrue(challenge('status').json['done'])
            self.assertEqual(qualify().status_code,200)
            self.assertEqual(notify.call_count,3)

    @patch.dict('os.environ',KHADIJA_QUOTE_CODES='verify-trial',QUOTE_CODE_SECRET='x'*40,
                QUOTE_VERIFY_KEY_SID='SK'+'a'*32,QUOTE_VERIFY_KEY_SECRET='x'*32,TWILIO_VERIFY_SERVICE_SID='VA'+'b'*32,
                QUOTE_CODE_DAILY_LIMIT='1',QUOTE_TEST_EMAIL='sample@example.com',QUOTE_TEST_PHONE='+14085550131')
    @patch('contact_check.enabled',return_value=True)
    @patch('contact_check.verify_request')
    def test_private_verify(self,verify,enabled):
        data=dict(name="Taylor",email="sample@example.com",phone="4085550131",zip="94550",
                  service="Roof Repair",message="Leak",street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",consent=True,version=self.page["version_id"])
        ref=self.public.post(self.page["public_url"],json=data).json['verification']
        def call(code=None):
            return self.public.post('/quote-code',json=dict(action='check' if code else 'start',ref=ref,code=code))
        with patch.dict('os.environ',QUOTE_TEST_PHONE='+14085550132'):
            self.assertEqual(call().status_code,503)
            verify.assert_not_called()
        sms=call
        sid='VE'+'a'*32
        verify.return_value=dict(status='pending',sid=sid)
        self.assertEqual(sms().json['channel'],'sms')
        verify.assert_called_once_with('Verifications',{'To':'+14085550131','Channel':'sms'},'+14085550131')
        self.assertEqual(sms('111111').status_code,400)
        verify.return_value=dict(status='approved',sid='VE'+'b'*32)
        self.assertEqual(sms('222222').status_code,400)
        verify.return_value=dict(status='approved',sid=sid)
        self.assertTrue(sms('333333').json['done'])
        verify.assert_called_with('VerificationCheck',{'VerificationSid':sid,'Code':'333333'},'+14085550131')

class MatchTests(unittest.TestCase):
    def test_gate(self):
        fixture=test_acquisition.AcquisitionTests()
        fixture.setUp()
        self.addCleanup(fixture.f.doCleanups)
        self.assertEqual(fixture.web.post('/match-request',data=dict(fixture.data,message=' ')).status_code,400)
        r=fixture.web.post('/match-request',data=fixture.data,follow_redirects=True)
        self.assertIn('Confirm your mobile number',r.text)
        lead=fixture.admin.get('/api/leads').json[0]
        self.assertEqual(lead['mail_ok'],0)
        self.assertEqual(fixture.admin.patch('/api/leads/'+lead['id'],headers=fixture.f.headers,json=dict(status='Qualified',previous='New')).status_code,409)
        with patch.dict('os.environ',QUOTE_CODE_SECRET='y'*40),patch('contact_check.enabled',return_value=True),patch('contact_check.verify_request',side_effect=provider) as notify:
            payload=dict(ref=lead["verification_ref"],action="start")
            self.assertEqual(fixture.web.post("/quote-code",json=payload).json["channel"],"sms")
            payload.update(action="check",code="777777")
            self.assertTrue(fixture.web.post("/quote-code",json=payload).json["done"])
            self.assertEqual(fixture.admin.patch('/api/leads/'+lead['id'],headers=fixture.f.headers,json=dict(status='Qualified',previous='New')).status_code,200)
            self.assertEqual(notify.call_count,2)
