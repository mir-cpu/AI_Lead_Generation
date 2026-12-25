import unittest
import test_business as fixtures

class LandingWorkflow(unittest.TestCase):
    def test_lifecycle(self):
        f = fixtures.BusinessTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        client, headers = f.client, f.headers
        visitor = fixtures.srv.app.test_client()
        cid = f.create().json["id"]
        response = client.post("/api/landing-pages/generate", json={"contractor_id":cid}, headers=headers)
        self.assertEqual(response.status_code, 201, response.data[:150])
        page = response.json
        base = "/api/landing-pages/" + page["page_id"]
        url = page["public_url"]
        self.assertEqual(client.get(page["preview_url"]).status_code, 200)
        self.assertEqual(visitor.get(url).status_code, 404)
        self.assertEqual(client.patch("/api/contractors/"+cid,json={"status":"active"},headers=headers).status_code,200)
        self.assertEqual(client.post(base+"/publish", json={"version":page["version"]}, headers=headers).status_code,200)
        self.assertIn(b'quote-form',visitor.get(url).data)
        self.assertNotIn(b'id="consent"', client.get(page["preview_url"]).data)
        self.assertEqual(visitor.get("/api/leads").status_code,401)
        self.assertEqual(visitor.get("/api/landing-pages").status_code,401)
        self.assertEqual(client.post(base+"/unpublish", json={}).status_code,403)
        data = dict(name="Demo User",email="demo@example.com",phone="408-555-0123",
                    zip="94550",service="Roof Repair",message="Test only",
                    street="123 Test Lane",property_city="Livermore",relationship="Owner",property_type="Single-family home",timeline="Within 30 days",contact_time="Morning",consent=True,version=page["version_id"])
        for field, value in [("consent",False),("zip","00000"),("service","Other"),("email","bad"),("phone","123")]:
            with self.subTest(field=field):
                self.assertEqual(visitor.post(url,json={**data,field:value}).status_code,400)
        self.assertEqual(visitor.post(url,json={**data,"version":"stale"}).status_code,409)
        self.assertEqual(client.get("/api/leads").json,[])
        self.assertEqual(visitor.post(url,json=data).status_code,201)
        self.assertEqual(visitor.post(url,json=data).status_code,200)
        leads = client.get("/api/leads").json
        self.assertEqual(len(leads),1)
        path = "/api/leads/"+leads[0]["id"]
        update = dict(previous="New",status="Contacted")
        self.assertEqual(visitor.patch(path,json=update).status_code,401)
        self.assertEqual(client.patch(path,json=update).status_code,403)
        self.assertIn("Contacted",client.get("/api/leads/statuses").json)
        self.assertEqual(client.patch(path,json=dict(update,status="Paid"),headers=headers).status_code,400)
        self.assertEqual(client.patch(path,json=update,headers=headers).status_code,200)
        self.assertEqual(client.patch(path,json=update,headers=headers).status_code,409)
        self.assertEqual(client.get("/api/leads").json[0]["status"],"Contacted")
        self.assertEqual(leads[0]["contractor"], f.data["name"])
        self.assertEqual(leads[0]["email"],data["email"])
        self.assertEqual(client.get("/api/dashboard").json["lead_count"],1)
        self.assertEqual(client.get("/api/dashboard").json["contractors"][0]["spent_cents"],0)
        self.assertEqual(client.post(base+"/unpublish", json={}, headers=headers).status_code,200)
        self.assertEqual(visitor.get(url).status_code,404)
        self.assertEqual(visitor.post(url,json=data).status_code,409)

if __name__ == "__main__":
    unittest.main()
