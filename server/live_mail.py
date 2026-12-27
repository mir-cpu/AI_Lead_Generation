"""Transactional email with durable attempt tracking."""
import gmail_sender
import hashlib
import hmac
import http.client
import json
import os
import re
import time
from flask import request, jsonify


def enabled():
    return bool(os.getenv("KHADIJA_LIVE_EMAIL")=="1" and os.getenv("RESEND_API_KEY")
                and address(os.getenv("KHADIJA_FROM_EMAIL","")))


def address(email):
    return re.fullmatch(r"[a-zA-Z0-9_.+%-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}",email)


def init(db):
    gmail_sender.init(db)
    db.run("""CREATE TABLE IF NOT EXISTS email_attempts(
        lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE, kind TEXT NOT NULL,
        digest TEXT NOT NULL, actor TEXT NOT NULL, started DOUBLE PRECISION NOT NULL,
        state TEXT NOT NULL, provider_id TEXT, PRIMARY KEY(lead_id,kind))""")


def submit(payload,key):
    conn=http.client.HTTPSConnection("api.resend.com",timeout=8)
    try:
        conn.request("POST","/emails",payload,{"Authorization":"Bearer "+os.environ["RESEND_API_KEY"],
                     "Content-Type":"application/json","Idempotency-Key":key,"User-Agent":"Khadija/1.0"})
        response=conn.getresponse()
        if response.status not in (200,201):
            return None
        data=json.loads(response.read(4096))
        return data.get("id") if isinstance(data,dict) else None
    finally:
        conn.close()


def homeowner_ready():
    sender=os.getenv("KHADIJA_FROM_EMAIL","").lower()
    return bool(enabled() and os.getenv("KHADIJA_HOMEOWNER_EMAIL","0")=="1"
                and not sender.endswith("@resend.dev"))


def confirmation(company,reference,scheduling):
    return dict(subject="Your roofing request has been qualified",
                body=f"Hello,\n\nOne Call One Pro reviewed and qualified your request for {company}. "
                     f"The contractor can now follow up with you. {scheduling}\n\n"
                     f"Reference {reference}\nOne Call One Pro Roofing Marketplace")


def register(app,d,current,drafts):
    gmail_sender.register(app,d,current)
    @app.route("/api/homeowner-email",methods=["GET","POST"])
    def homeowner_check():
        session=current()
        if not session:
            return jsonify(error="Unauthorized"),401
        db=d()
        sender=os.getenv("KHADIJA_FROM_EMAIL","").lower()
        test=bool(db.pg and os.getenv("RESEND_API_KEY") and sender=="onboarding@resend.dev")
        if request.method=="GET":
            message=("Homeowner email is enabled for new qualified production requests."
                     if db.pg and homeowner_ready() else
                     "Homeowner email paused. Verify a sending domain in Resend and configure the live sender."
                     if test else "Homeowner email paused. Check the live sender, KHADIJA_LIVE_EMAIL and KHADIJA_HOMEOWNER_EMAIL settings.")
            return jsonify(message=message,test=test)
        token=request.headers.get("X-CSRF-Token","")
        if not token.isascii() or not hmac.compare_digest(token,session["csrf"]):
            return jsonify(error="Forbidden"),403
        if not test or request.get_json(silent=True)!={"check":True}:
            return jsonify(error="Test sender unavailable."),403
        # Only the test account owner can receive this generic check via resend.dev.
        pilot=db.run("SELECT contact_email FROM contractors WHERE slug=? FOR UPDATE",
                     ("khadija-private-pilot-1217",)).fetchone()
        if not pilot or not address(pilot["contact_email"]):
            return jsonify(error="Private pilot unavailable."),409
        day=time.strftime("%Y-%m-%d",time.gmtime())
        event="homeowner_email_check:"+day
        if db.run("SELECT 1 FROM audit WHERE event=?",(event,)).fetchone():
            return jsonify(error="Already attempted today. Check Resend."),409
        db.run("INSERT INTO audit VALUES(?,?,?,?)",(time.time(),session["email"],event,request.remote_addr))
        db.commit()
        message=confirmation("One Call One Pro Test Contractor","TEST","No appointment was scheduled.")
        payload=json.dumps(dict({"from":sender},to=[pilot["contact_email"]],
                    subject="[Test] "+message["subject"],text="Delivery test only. No real request.\n\n"+message["body"]))
        try:
            receipt=submit(payload,"khadija/homeowner-check/"+day)
        except (OSError,ValueError,http.client.HTTPException):
            receipt=None
        if not receipt:
            return jsonify(error="Send unconfirmed. Check Resend before retrying."),502
        return jsonify(message="Test accepted by Resend. Check the private pilot inbox.")

    @app.post("/api/leads/<lid>/email/<kind>")
    def send_email(lid,kind):
        session=current()
        if not session:
            return jsonify(error="Unauthorized"),401
        csrf=request.headers.get("X-CSRF-Token","")
        if not csrf.isascii() or not hmac.compare_digest(csrf,session["csrf"]):
            return jsonify(error="Forbidden"),403
        if not enabled() or kind not in ("Customer","Contractor"):
            return jsonify(error="Live email disabled."),403
        db=d()
        if not db.pg:
            return jsonify(error="Live delivery requires PostgreSQL."),403
        from marketplace_launch import demo_lead
        if demo_lead(db,lid):
            return {"error":"Demo budget only. Live delivery and checkout are disabled."},403
        preview=drafts(lid)
        if isinstance(preview,tuple):
            return preview
        data=request.get_json(silent=True)
        if not isinstance(data,dict) or not isinstance(data.get("approve"),dict):
            return jsonify(error="Refresh and confirm the exact draft."),409
        return deliver(db,lid,kind,session["email"],preview.get_json(),data["approve"])


def deliver(db,lid,kind,actor,preview,approval=None,gmail=None):
    """Manual and queued requests share a single durable attempt per recipient type."""
    mail=next(m for m in preview["messages"] if m["kind"]==kind)
    if (approval is not None and approval!=mail) or not mail["to"]:
        return jsonify(error="Refresh and confirm the exact draft."),409
    recipients=list(dict.fromkeys(x.strip() for x in mail["to"].split(",")))
    if (kind=="Customer" and len(recipients)!=1) or not all(map(address,recipients)):
        return jsonify(error="Review recipient addresses."),400
    row=db.run("""SELECT c.status,c.notification_emails,c.name,l.status AS stage,o.company,o.state
       FROM contractors c JOIN leads l ON l.contractor_id=c.id JOIN demo_outbox o ON o.lead_id=l.id
       JOIN quote_permissions a ON a.lead_id=l.id JOIN lead_reservations b ON b.lead_id=l.id WHERE l.id=? FOR UPDATE OF c,l,o""",(lid,)).fetchone()
    if (not row or row["status"]!="active" or row["stage"]!="Qualified" or row["state"]!="Draft"
            or row["company"]!=row["name"] or (kind=="Contractor" and row["notification_emails"]!=mail["to"])):
        return jsonify(error="Requires a qualified, consented lead with current contractor details."),409
    if gmail:
        import contractor_mail
        from marketplace_launch import demo_lead
        if actor!="automatic" or kind not in ("Customer","Contractor"):
            return jsonify(error="Automatic delivery only."),403
        if kind=="Contractor":
            if (not contractor_mail.ready(db,lid) or recipients!=[contractor_mail.route(db,lid)]
                    or gmail["email"] not in contractor_mail.SENDERS):
                return jsonify(error="No approved contractor destination."),403
            mail=dict(subject="One Call One Pro roofing request for "+row["company"],
                      body="Hello "+row["company"]+" team,\n\nA homeowner requested a quote from your team through One Call One Pro. "
                           "Please use the contact details below for this request only.\n\n"+mail["body"]+
                           "\n\nFor help with this referral, reply to One Call One Pro.")
        else:
            mail=gmail_sender.message(demo_lead(db,lid) and not contractor_mail.route(db,lid),row["company"],lid)
    from mail_rehearsal import Rehearsal
    if isinstance(db,Rehearsal):
        if not gmail or recipients!=[contractor_mail.BRAND_SENDER] or gmail["email"]!=recipients[0] or not lid.startswith("QA-"):
            raise ValueError("Rehearsal restricted to brand inbox")
        mail=dict(subject=mail["subject"]+" (practice "+lid+")",
                  body="One Call One Pro staff practice. All details are fictional. No action is needed.\n\n"+mail["body"])
    payload=json.dumps({"from":gmail["email"] if gmail else os.environ["KHADIJA_FROM_EMAIL"],"to":recipients,
                       "subject":mail["subject"],"text":mail["body"]},sort_keys=True)
    digest=hashlib.sha256(payload.encode()).hexdigest()
    inserted=db.run("""INSERT INTO email_attempts(lead_id,kind,digest,actor,started,state)
          VALUES(?,?,?,?,?,'Pending') ON CONFLICT(lead_id,kind) DO NOTHING""",
          (lid,kind,digest,actor,time.time()))
    db.commit()
    if not inserted.rowcount:
        return jsonify(error="Already attempted. Check the provider before further action."),409
    try:
        receipt=(gmail_sender.send(gmail,recipients[0],mail) if gmail else
                 submit(payload,"khadija/"+lid+"/"+kind))
    except gmail_sender.ERRORS:
        receipt=None
    accepted=isinstance(receipt,str) and bool(receipt)
    state="Accepted" if accepted else "Needs review"
    db.run("UPDATE email_attempts SET state=?,provider_id=? WHERE lead_id=? AND kind=?",
           (state,receipt if accepted else None,lid,kind))
    db.commit()
    if not accepted:
        return jsonify(error="Acceptance unconfirmed. Check the provider. Do not resend."),502
    return jsonify(state=state)

