"""Gmail-only routing for specifically approved marketplace listings."""
import re
import os
from marketplace_launch import PROFILES, company_id

SENDER="rooferskhadija@gmail.com"
BRAND_SENDER="onecallonepro@gmail.com"
SENDERS=(SENDER,BRAND_SENDER)
APPROVED={"moran","abrc"}
NOTICE="I authorize One Call One Pro to email my name, phone, email, ZIP code and project description to this contractor for quote follow-up."
MATCH_NOTICE=NOTICE.replace("this contractor","one matched contractor")

# Previously submitted permissions keep their exact, original wording.
LEGACY_NOTICES = tuple(n.replace("One Call One Pro", "Khadija") for n in (NOTICE, MATCH_NOTICE))

def route(db,lid):
    row=db.run("""SELECT c.id,c.slug,c.name,c.license,c.notification_emails,o.recipients,o.company,
         p.wording,l.customer_name,q.message,q.email,v.sms_ok
         FROM leads l JOIN contractors c ON c.id=l.contractor_id
         JOIN quote_permissions p ON p.lead_id=l.id JOIN quote_details q ON q.lead_id=l.id
         JOIN contact_checks v ON v.fingerprint=q.fingerprint
         JOIN demo_outbox o ON o.lead_id=l.id
         WHERE l.id=?""",(lid,)).fetchone()
    if not row or row["slug"] not in APPROVED:
        return None
    profile=next((p for p in PROFILES if p["slug"]==row["slug"]),None)
    if not profile or row["name"]!=profile["name"] or row["license"]!=profile["license"]:
        return None
    if row["id"]!=company_id(row["slug"]) and not db.run(
        "SELECT 1 FROM audit WHERE event=?",("demo_marketplace:"+row["id"],)).fetchone():
        return None
    if not row["wording"].endswith((NOTICE,MATCH_NOTICE) + LEGACY_NOTICES):
        return None
    if re.search(r"\b(demo|fictional|sample test|test lead|test quote|test only|do not contact|no contact)\b",
                 row["customer_name"]+" "+row["message"],re.I) or re.search(r"\btest\b",row["customer_name"],re.I):
        return None
    from mail_rehearsal import Rehearsal
    address=BRAND_SENDER if isinstance(db,Rehearsal) else profile["contact_email"]
    if not row["sms_ok"] or row["company"]!=row["name"] or row["recipients"]!=address or row["notification_emails"]!=address:
        return ""
    return address

def ready(db,lid):
    import gmail_sender
    return bool(db.pg and route(db,lid) and gmail_sender.active(db) in SENDERS
                and os.getenv("KHADIJA_PAUSE_CONTRACTOR_GMAIL")!="1")
