import hashlib, json, os
from delivery import prepare
from landing_pages import utc_now

CID='692fda00bd1a484f84cddd7b92cdb8f7'
OLD='cefd4b7a-e03a-43a9-a102-6b552fbbe311'

SMS='53bc68ad-54d2-4b4b-9915-791e81a39981'

CRM='f055072a-bbe6-45a8-b6a7-d61761c05191'

LID='b17de846-507d-471c-b748-a744e99c1db1'

def approved(address):
    return hashlib.sha256(address.encode()).hexdigest()=='2142cc3339098fd53aa23c570423d4dbd026a610d1e3cb64adac3ff534b5c619'

def seed(db):
    if not os.getenv('STRIPE_SECRET_KEY','').startswith('sk_test_') or not os.getenv('STRIPE_WEBHOOK_SECRET','').startswith('whsec_'):
        return
    row=db.run("""SELECT c.notification_emails,c.contact_phone,v.id AS vid FROM contractors c
        JOIN landing_pages p ON p.contractor_id=c.id
        JOIN landing_page_versions v ON v.landing_page_id=p.id
        WHERE c.id=? AND c.slug='khadija-private-pilot-1217'
        AND c.name='Khadija Private Email Pilot' AND c.status IN ('paused','active')
        AND c.monthly_budget_cents=400 AND c.lead_price_cents=100
        AND p.status='draft' AND v.is_published=0 AND v.version=1
        FOR UPDATE OF c""",(CID,)).fetchone()
    if not row or not approved(row['notification_emails']):
        db.c.rollback()
        return
    existing=db.run('SELECT id FROM leads WHERE contractor_id=?',(CID,)).fetchall()
    if {x['id'] for x in existing}=={OLD,SMS,CRM}:
        now=utc_now()
        db.run("""INSERT INTO leads(id,contractor_id,customer_name,city,service,created_at)
            VALUES(?,?,'Stripe Sandbox Pilot','Phoenix','Roof Repair',?)""",(LID,CID,now))
        db.run("""INSERT INTO quote_details(lead_id,version_id,email,phone,zip,message,fingerprint)
            VALUES(?,?,'stripe-pilot-b17de846@example.com','4805550112','85001','Fictional leak repair request. Demo only. Do not contact.',?)""",
            (LID,row['vid'],hashlib.sha256(LID.encode()).hexdigest()))
        db.run("INSERT INTO quote_permissions(lead_id,captured_at,wording) VALUES(?,?,?)",
            (LID,now,'Synthetic test only. Owner authorized one simulated USD 1 checkout. No homeowner contact.'))
        prepare(db,LID,CID,now)
        db.run("UPDATE contractors SET status='active' WHERE id=?",(CID,))
    elif {x['id'] for x in existing}!={OLD,SMS,CRM,LID}:
        db.c.rollback()
        return
    db.commit()
    os.environ.update(KHADIJA_AUTO_CHANNELS=json.dumps({CID:['checkout']}),KHADIJA_SMS='0',
                      KHADIJA_LIVE_EMAIL='0',KHADIJA_JOBBER='0',KHADIJA_CHECKOUT='1',
                      KHADIJA_JOBBER_OAUTH='0',KHADIJA_PUBLIC_ORIGIN='https://khadija-admin.onrender.com')
