"""Staff-only qualification rehearsal. All fixture writes roll back together."""
import secrets

class Rehearsal:
    pg=True
    def __init__(self,db):
        self.run=db.run
        self.c=db.c
    def commit(self):
        pass  # Never release the temporary schema during dispatch.


def run(db):
    import contractor_mail as cm, delivery, dispatch, gmail_sender, contact_check
    from marketplace_launch import company_id, PROFILES
    inbox=cm.BRAND_SENDER
    ref="QA-"+secrets.token_hex(5).upper()
    fixture=Rehearsal(db)
    try:
        # No production table is in scope during qualification or delivery.
        for table in ("leads contractors quote_details quote_permissions contact_checks "
                      "demo_outbox appointments lead_reservations qualification_tasks "
                      "email_attempts audit budget_invites").split():
            db.run(f"CREATE TEMP TABLE {table} ON COMMIT DROP AS SELECT * FROM public.{table} WITH NO DATA")
        db.run("CREATE TEMP TABLE gmail_authorization ON COMMIT DROP AS SELECT * FROM public.gmail_authorization WHERE slot='sender'")
        db.run("SET LOCAL search_path TO pg_temp")
        db.run("CREATE UNIQUE INDEX qa_tasks ON qualification_tasks(lead_id,kind)")
        db.run("CREATE UNIQUE INDEX qa_attempts ON email_attempts(lead_id,kind)")
        if gmail_sender.active(fixture)!=inbox:
            raise ValueError("Wrong sender")
        p=next(p for p in PROFILES if p["slug"]=="moran")
        cid=company_id(p["slug"])
        db.run("""INSERT INTO contractors(id,slug,name,license,status,notification_emails,monthly_budget_cents,lead_price_cents)
                  VALUES(?,?,?,?,'active',?,10000,1000)""",(cid,p["slug"],p["name"],p["license"],inbox))
        db.run("INSERT INTO leads(id,contractor_id,customer_name,service,status) VALUES(?,?,'Alex Rivera','Roof Repair','New')",(ref,cid))
        db.run("""INSERT INTO quote_details(lead_id,fingerprint,email,phone,zip,message)
                  VALUES(?,?,?,'4085550131','94550','Water is coming through the garage roof after the rain.')""",(ref,ref,inbox))
        db.run("INSERT INTO quote_permissions(lead_id,wording) VALUES(?,?)",(ref,cm.NOTICE))
        db.run("INSERT INTO contact_checks(fingerprint,sms_ok) VALUES(?,1)",(ref,))
        delivery.prepare(fixture,ref,cid,delivery.now_utc())
        if contact_check.pending(fixture,ref) or not cm.ready(fixture,ref) or delivery.reserve(fixture,ref,"staff rehearsal"):
            raise ValueError("Qualification blocked")
        db.run("UPDATE leads SET status='Qualified' WHERE id=? AND status='New'",(ref,))
        dispatch.enqueue(fixture,ref)
        if dispatch.status(fixture,ref)!={"gmail":"Queued","contractor_gmail":"Queued"}:
            raise ValueError("Unexpected destinations")
        for _ in range(2):
            dispatch.process_one(fixture)
            if "Needs review" in dispatch.status(fixture,ref).values():
                raise ValueError("Review mailbox")
        if dispatch.status(fixture,ref)!={"gmail":"Accepted","contractor_gmail":"Accepted"}:
            raise ValueError("Incomplete delivery")
        return ref
    finally:
        db.c.rollback()
