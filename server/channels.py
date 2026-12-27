"""Contractor notifications and per-lead Stripe Checkout. Off by default."""
import jobber_auth
import jobber
import base64
import hmac
import http.client
import json
import os
import re
import time
from urllib.parse import urlencode
from flask import jsonify, request

from growth import public_origin
BASE = public_origin() or "https://khadija-admin.onrender.com"


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS contractor_actions(
        lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, actor TEXT NOT NULL, created DOUBLE PRECISION NOT NULL,
        state TEXT NOT NULL, external_id TEXT UNIQUE, checkout_url TEXT,
        PRIMARY KEY(lead_id,kind))""")
    db.run("""CREATE TABLE IF NOT EXISTS stripe_receipts(
        session_id TEXT PRIMARY KEY, lead_id TEXT UNIQUE NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
        amount_cents INTEGER NOT NULL, received DOUBLE PRECISION NOT NULL)""")


def twilio_credentials(sid):
    key=os.getenv("TWILIO_API_KEY_SID","")
    secret=os.getenv("TWILIO_API_KEY_SECRET","")
    if key or secret:
        if not re.fullmatch("SK[0-9a-fA-F]{32}",key) or not secret.strip():
            raise ValueError("Incomplete Twilio API key")
        return key,secret
    token=os.getenv("TWILIO_AUTH_TOKEN","")
    if not token:
        raise ValueError("Missing Twilio credentials")
    return sid,token


def twilio_auth(sid):
    return base64.b64encode(":".join(twilio_credentials(sid)).encode()).decode()


def configured(db,kind):
    if not db.pg or os.getenv("KHADIJA_"+kind.upper())!="1":
        return False
    if kind=="sms":
        try:
            twilio_credentials(os.getenv("TWILIO_ACCOUNT_SID",""))
        except ValueError:
            return False
    if kind=="jobber" and jobber_auth.enabled():
        return bool(os.getenv("JOBBER_ACCOUNTS") and os.getenv("JOBBER_VERSION"))
    keys={"jobber":("JOBBER_GRANTS","JOBBER_VERSION"),"sms":("TWILIO_ACCOUNT_SID","TWILIO_FROM","KHADIJA_SMS_OPT_INS"),
          "checkout":("STRIPE_SECRET_KEY","STRIPE_WEBHOOK_SECRET")}
    return all(os.getenv(k) for k in keys[kind])


def recipient(row):
    # Operator must independently record the contractor's opt-in and remove revoked entries.
    try:
        opted=json.loads(os.getenv("KHADIJA_SMS_OPT_INS","{}"))
        number=opted.get(row["contractor_id"])
    except (ValueError,AttributeError):
        return None
    if not isinstance(number,str) or not re.fullmatch(r"\+1[0-9]{10}",number):
        return None
    digits=re.sub("[^0-9]","",row["contact_phone"])
    return number if digits in (number[1:],number[2:]) else None


def sms(to,body):
    sid=os.environ["TWILIO_ACCOUNT_SID"]
    if not re.fullmatch("AC[0-9a-fA-F]{32}",sid):
        raise ValueError()
    auth=twilio_auth(sid)
    conn=http.client.HTTPSConnection("api.twilio.com",timeout=8)
    try:
        conn.request("POST",f"/2010-04-01/Accounts/{sid}/Messages.json",
                     urlencode({"To":to,"From":os.environ["TWILIO_FROM"],"Body":body}),
                     {"Authorization":"Basic "+auth,"Content-Type":"application/x-www-form-urlencoded"})
        res=conn.getresponse()
        if res.status!=201:
            raise ValueError()
        return json.loads(res.read(8192))["sid"]
    finally:
        conn.close()


def checkout(row):
    import stripe
    lid=row["lead_id"]
    # The contractor gets a hosted link. Never include homeowner details.
    session=stripe.checkout.Session.create(
        api_key=os.environ["STRIPE_SECRET_KEY"],idempotency_key="khadija-"+lid,
        mode="payment",payment_method_types=["card"],customer_email=row["contact_email"],
        client_reference_id=lid,metadata={"lead_id":lid,"contractor_id":row["contractor_id"]},
        line_items=[{"quantity":1,"price_data":{"currency":"usd","unit_amount":row["amount_cents"],
                    "product_data":{"name":"One Call One Pro qualified lead "+lid[:8]}}}],
        success_url=BASE+"/checkout/return",cancel_url=BASE+"/checkout/cancel")
    if not session.url.startswith("https://checkout.stripe.com/"):
        raise ValueError()
    return session.id,session.url


def details(db,lid):
    row=db.run("""SELECT r.*,c.contact_phone,c.contact_email,c.status AS active,c.name,
              l.customer_name,q.email AS customer_email,l.status AS stage,o.state AS draft,o.company FROM lead_reservations r
              JOIN contractors c ON c.id=r.contractor_id JOIN leads l ON l.id=r.lead_id
              JOIN quote_details q ON q.lead_id=l.id JOIN demo_outbox o ON o.lead_id=l.id JOIN quote_permissions p ON p.lead_id=l.id
              WHERE r.lead_id=?""",(lid,)).fetchone()
    if not row:
        return None,{}
    import budget
    actions={}
    for kind in ("sms","checkout","jobber"):
        if kind=="checkout" and budget.enrolled(db,row["contractor_id"]):
            continue
        if not configured(db,kind):
            continue
        old=db.run("SELECT state,checkout_url FROM contractor_actions WHERE lead_id=? AND kind=?",
                   (lid,kind)).fetchone()
        if old:
            actions[kind]=dict(old)
            continue
        if (row["stage"]!="Qualified" or row["active"]!="active" or row["draft"]!="Draft"
                or row["company"]!=row["name"]):
            continue
        if kind=="sms":
            phone=recipient(row)
            if phone:
                actions[kind]=dict(to=phone,body=f"One Call One Pro: New qualified roofing request {lid[:8]}. Open your contractor portal. Reply STOP to opt out.")
        elif kind=="jobber":
            preview=jobber.preview(row,db)
            if preview:
                actions[kind]=preview
        elif re.fullmatch(r"[^@\s,]+@[^@\s,]+\.[^@\s,]+",row["contact_email"]):
            actions[kind]=dict(to=row["contact_email"],cents=row["amount_cents"])
    return row,actions


def register(app,d,current):
    @app.post("/api/leads/<lid>/sms-status")
    def refresh_sms(lid):
        user=current()
        if not user:
            return jsonify(error="Unauthorized"),401
        token=request.headers.get("X-CSRF-Token","")
        db=d()
        if not token.isascii() or not hmac.compare_digest(token,user["csrf"]) or not configured(db,"sms"):
            return jsonify(error="Forbidden"),403
        row=db.run("SELECT external_id,state FROM contractor_actions WHERE lead_id=? AND kind='sms'",(lid,)).fetchone()
        if not row or not row["external_id"]:
            return jsonify(error="No accepted SMS"),409
        db.commit()
        try:
            state=message_status(row["external_id"])
        except Exception:
            return jsonify(error="Could not verify delivery. Check Twilio."),502
        updated=db.run("""UPDATE contractor_actions SET state=? WHERE lead_id=? AND kind='sms'
                       AND external_id=? AND state=?""",(state,lid,row["external_id"],row["state"]))
        db.commit()
        if not updated.rowcount:
            return jsonify(error="Refresh the lead."),409
        return jsonify(state=state)


    @app.post("/api/leads/<lid>/contractor/<kind>")
    def act(lid,kind):
        user=current()
        if not user:
            return jsonify(error="Unauthorized"),401
        token=request.headers.get("X-CSRF-Token","")
        if not token.isascii() or not hmac.compare_digest(token,user["csrf"]):
            return jsonify(error="Forbidden"),403
        db=d()
        from marketplace_launch import demo_lead
        if demo_lead(db,lid):
            return {"error":"Demo budget only. Live delivery and checkout are disabled."},403
        if kind not in ("sms","checkout","jobber") or not configured(db,kind):
            return jsonify(error="Integration disabled."),403
        approval=request.get_json(silent=True)
        if not isinstance(approval,dict):
            return jsonify(error="Review the action first."),409
        return deliver(db,lid,kind,user["email"],approval)

    @app.get("/checkout/return")
    def checkout_return():
        return "Thank you. Payment confirmation is handled by Stripe."

    @app.get("/checkout/cancel")
    def checkout_cancel():
        return "Checkout closed. Contact your One Call One Pro coordinator if you need assistance."

    @app.post("/api/leads/<lid>/payment-status")
    def payment_status(lid):
        user=current()
        if not user:
            return jsonify(error="Unauthorized"),401
        csrf=request.headers.get("X-CSRF-Token","")
        db=d()
        if not csrf.isascii() or not hmac.compare_digest(csrf,user["csrf"]) or not configured(db,"checkout"):
            return jsonify(error="Forbidden"),403
        row=db.run("""SELECT state,external_id FROM contractor_actions
                      WHERE lead_id=? AND kind='checkout'""",(lid,)).fetchone()
        if not row or not row["external_id"]:
            return jsonify(error="No saved checkout session."),409
        if row["state"]=="Paid":
            return jsonify(state="Paid")
        db.commit()
        import stripe
        try:
            session=stripe.checkout.Session.retrieve(row["external_id"],api_key=os.environ["STRIPE_SECRET_KEY"])
            if session["id"]!=row["external_id"]:
                raise ValueError()
            state=apply_session(db,session,session["livemode"],session["status"])
        except Exception:
            db.c.rollback()
            return jsonify(error="Could not verify the session. Check Stripe before further action."),502
        return jsonify(state=state)

    @app.post("/stripe/webhook")
    def payment():
        db=d()
        # Shared sandbox endpoint also handles prepaid sessions when per-lead billing is off.
        import budget
        if not configured(db,"checkout"):
            if budget.mode()=="sandbox" and budget.credentials() and os.getenv("STRIPE_WEBHOOK_SECRET","").startswith("whsec_"):
                return app.view_functions["budget_event"](legacy=True)
            return "",404
        import stripe
        request.max_content_length=262144
        try:
            event=stripe.Webhook.construct_event(request.get_data(),request.headers.get("Stripe-Signature",""),
                                                os.environ["STRIPE_WEBHOOK_SECRET"])
            statuses={"checkout.session.expired":"expired","checkout.session.completed":"complete"}
            if event["type"] not in statuses:
                return "",200
            if (event["data"]["object"]["metadata"] or {}).get("purpose")=="monthly_budget":
                if budget.mode()!="sandbox":
                    return "",200
                return app.view_functions["budget_event"](legacy=True)
            apply_session(db,event["data"]["object"],event["livemode"],statuses[event["type"]])
        except (TypeError,ValueError,stripe.SignatureVerificationError,KeyError):
            return "",400
        except LookupError:
            return "",409
        return "",200


def apply_session(db,s,live,status):
    """Shared verification for signed Stripe events and authenticated retrieval."""
    if type(live) is not bool or live!=os.environ["STRIPE_SECRET_KEY"].startswith(("sk_live_","rk_live_")):
        raise ValueError()
    row=db.run("""SELECT r.*,a.state AS payment_state FROM contractor_actions a
                  JOIN lead_reservations r ON r.lead_id=a.lead_id
                  WHERE a.kind='checkout' AND a.external_id=? FOR UPDATE OF a""",(s["id"],)).fetchone()
    if not row:
        raise LookupError()
    if (s["mode"]!="payment" or s["currency"]!="usd" or s["amount_total"]!=row["amount_cents"]
            or s["client_reference_id"]!=row["lead_id"] or s["metadata"]["lead_id"]!=row["lead_id"]
            or s["metadata"]["contractor_id"]!=row["contractor_id"]):
        raise ValueError()
    if row["payment_state"]=="Paid" or status=="open":
        db.commit()
        return row["payment_state"]
    if status=="expired":
        db.run("""UPDATE contractor_actions SET state='Expired',checkout_url=NULL
              WHERE external_id=? AND kind='checkout' AND state='Awaiting payment'""",(s["id"],))
        db.commit()
        return "Expired"
    if status!="complete" or s["payment_status"]!="paid":
        raise ValueError()
    db.run("""INSERT INTO stripe_receipts(session_id,lead_id,amount_cents,received)
              VALUES(?,?,?,?) ON CONFLICT(session_id) DO NOTHING""",
           (s["id"],row["lead_id"],row["amount_cents"],time.time()))
    db.run("UPDATE contractor_actions SET state='Paid',checkout_url=NULL WHERE external_id=? AND kind='checkout'",(s["id"],))
    db.commit()
    return "Paid"


def message_status(message_id):
    sid=os.environ["TWILIO_ACCOUNT_SID"]
    if not re.fullmatch("AC[0-9a-fA-F]{32}",sid) or not re.fullmatch("SM[0-9a-fA-F]{32}",message_id):
        raise ValueError()
    auth=twilio_auth(sid)
    conn=http.client.HTTPSConnection("api.twilio.com",timeout=8)
    try:
        conn.request("GET",f"/2010-04-01/Accounts/{sid}/Messages/{message_id}.json",
                     headers={"Authorization":"Basic "+auth})
        response=conn.getresponse()
        if response.status!=200:
            raise ValueError()
        data=json.loads(response.read(16384))
        state=data["status"]
        if (data["sid"]!=message_id or data["account_sid"]!=sid or
            state not in ("accepted","queued","sending","sent","delivered","failed","undelivered","canceled")):
            raise ValueError()
        return state.capitalize()
    finally:
        conn.close()


def deliver(db,lid,kind,actor,approval=None):
    db.run("SELECT id FROM leads WHERE id=? FOR UPDATE",(lid,))
    db.run("SELECT id FROM contractors WHERE id=(SELECT contractor_id FROM leads WHERE id=?) FOR UPDATE",(lid,))
    row,actions=details(db,lid)
    action=actions.get(kind)
    if not action or action.get("state") or (approval is not None and approval!=action):
        return jsonify(error="Refresh this lead and review eligibility."),409
    if kind=="jobber":
        duplicate=db.run("""SELECT 1 FROM contractor_actions a
            JOIN leads l ON l.id=a.lead_id JOIN quote_details q ON q.lead_id=l.id
            WHERE a.kind='jobber' AND l.contractor_id=? AND lower(q.email)=lower(?) LIMIT 1""",
            (row["contractor_id"],action["email"])).fetchone()
        if duplicate:
            return jsonify(error="This email already has a Jobber attempt for this contractor. Check Jobber first."),409
    db.run("""INSERT INTO contractor_actions(lead_id,kind,actor,created,state)
              VALUES(?,?,?,?,'Pending')""",(lid,kind,actor,time.time()))
    db.commit()
    try:
        if kind=="sms":
            external,url=sms(action["to"],action["body"]),None
        elif kind=="jobber":
            external,url=jobber.create(row["contractor_id"],action,db),None
        else:
            external,url=checkout(row)
        if not external:
            raise ValueError()
    except Exception:
        db.c.rollback()
        db.run("UPDATE contractor_actions SET state='Needs review' WHERE lead_id=? AND kind=?",(lid,kind))
        db.commit()
        return jsonify(error="Check the provider before retrying. No automatic retry."),502
    state={"sms":"Accepted","checkout":"Awaiting payment","jobber":"Client created"}[kind]
    db.run("""UPDATE contractor_actions SET state=?,external_id=?,checkout_url=?
              WHERE lead_id=? AND kind=?""",(state,external,url,lid,kind))
    db.commit()
    return jsonify(state=state,checkout_url=url)
