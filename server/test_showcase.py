import io
import unittest
from unittest.mock import patch
from PIL import Image
import test_delivery
import test_acquisition

class ShowcaseTests(unittest.TestCase):
    setUp=test_delivery.DeliveryTests.setUp
    change=test_delivery.DeliveryTests.change

    @patch.dict('os.environ',QUOTE_CODE_SECRET='k'*40,QUOTE_CODE_DAILY_LIMIT='10')
    @patch('contact_check.enabled',return_value=True)
    @patch('contact_check.notify')
    def test_lockout(self,notify,enabled):
        data=dict(name="Alex",email="sample@example.com",phone="4085550131",zip="94550",
                  service="Roof Repair",message="Leak",street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",consent=True,version=self.page["version_id"])
        ref=self.public.post(self.page["public_url"],json=data).json['verification']
        self.public.post('/quote-code',json=dict(action="start",ref=ref))
        real=notify.call_args.args[3]
        bad="111111" if real!="111111" else "222222"
        for value in [bad]*5+[real]:
            self.assertEqual(self.public.post('/quote-code',json=dict(action="check",ref=ref,code=value)).status_code,400)
        self.assertEqual(self.admin.get('/api/leads').json[0]['mail_ok'],0)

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
    @patch('contact_check.notify')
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
            channel='email'
            self.assertEqual(challenge().json['channel'],channel)
            self.assertEqual(challenge('resend').status_code,429)
            code=notify.call_args.args[3]
            self.assertEqual(challenge('check','000001' if code=='000000' else '000000').status_code,400)
            self.assertEqual(qualify().status_code,409)
            self.assertTrue(challenge('check',code).json['done'])
            self.assertEqual(qualify().status_code,200)
            self.assertEqual(notify.call_count,1)

    @patch.dict('os.environ',KHADIJA_QUOTE_CODES='verify-trial',QUOTE_CODE_SECRET='x'*40,
                QUOTE_VERIFY_KEY_SID='SK'+'a'*32,QUOTE_VERIFY_KEY_SECRET='x'*32,TWILIO_VERIFY_SERVICE_SID='VA'+'b'*32,
                QUOTE_CODE_DAILY_LIMIT='1',QUOTE_TEST_EMAIL='sample@example.com',QUOTE_TEST_PHONE='+14085550131')
    @patch('contact_check.enabled',return_value=True)
    @patch('contact_check.notify')
    @patch('contact_check.verify_request')
    def test_private_verify(self,verify,notify,enabled):
        data=dict(name="Taylor",email="sample@example.com",phone="4085550131",zip="94550",
                  service="Roof Repair",message="Leak",street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",consent=True,version=self.page["version_id"])
        ref=self.public.post(self.page["public_url"],json=data).json['verification']
        def call(code=None):
            return self.public.post('/quote-code',json=dict(action='check' if code else 'start',ref=ref,code=code))
        self.assertEqual(call().json["channel"],"email")
        status=call(notify.call_args.args[3]).json
        self.assertTrue(status["done"] and status["optional_sms"])
        self.assertTrue(call().json["done"])
        verify.assert_not_called()
        def sms(code=None):
            return self.public.post('/quote-code',json=dict(action="check_sms" if code else "request_sms",ref=ref,code=code))
        with patch.dict('os.environ',QUOTE_TEST_PHONE='+14085550132'):
            self.assertFalse(sms().json['optional_sms'])
            verify.assert_not_called()
        sid='VE'+'a'*32
        verify.return_value=dict(status='pending',sid=sid)
        self.assertEqual(sms().json['channel'],'sms')
        verify.assert_called_once_with('Verifications',{'To':'+14085550131','Channel':'sms'})
        self.assertEqual(sms('111111').status_code,400)
        verify.return_value=dict(status='approved',sid='VE'+'b'*32)
        self.assertEqual(sms('222222').status_code,400)
        verify.return_value=dict(status='approved',sid=sid)
        self.assertTrue(sms('333333').json['done'])
        verify.assert_called_with('VerificationCheck',{'VerificationSid':sid,'Code':'333333'})
        self.assertEqual(notify.call_count,1)

class MatchTests(unittest.TestCase):
    def test_gate(self):
        fixture=test_acquisition.AcquisitionTests()
        fixture.setUp()
        self.addCleanup(fixture.f.doCleanups)
        self.assertEqual(fixture.web.post('/match-request',data=dict(fixture.data,message=' ')).status_code,400)
        r=fixture.web.post('/match-request',data=fixture.data,follow_redirects=True)
        self.assertIn('Confirm your email',r.text)
        lead=fixture.admin.get('/api/leads').json[0]
        self.assertEqual(lead['mail_ok'],0)
        self.assertEqual(fixture.admin.patch('/api/leads/'+lead['id'],headers=fixture.f.headers,json=dict(status='Qualified',previous='New')).status_code,409)
        with patch.dict('os.environ',QUOTE_CODE_SECRET='y'*40),patch('contact_check.enabled',return_value=True),patch('contact_check.notify') as notify:
            payload=dict(ref=lead["verification_ref"],action="start")
            self.assertEqual(fixture.web.post("/quote-code",json=payload).json["channel"],"email")
            payload.update(action="check",code=notify.call_args.args[3])
            self.assertTrue(fixture.web.post("/quote-code",json=payload).json["done"])
            self.assertEqual(fixture.admin.patch('/api/leads/'+lead['id'],headers=fixture.f.headers,json=dict(status='Qualified',previous='New')).status_code,200)
            notify.assert_called_once()
