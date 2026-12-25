"""First-month and renewal checkout with mode-bound contractor enrollment."""
import os, secrets, re
from datetime import datetime, timezone
from flask import request, jsonify, render_template_string, abort

def month():
    return datetime.now(timezone.utc).strftime("%Y-%m")

def enabled():
    return mode()=="live" or os.getenv("RENDER_EXTERNAL_HOSTNAME")=="khadija-admin.onrender.com" or os.getenv("KHADIJA_PREPAID_SANDBOX")=="1"

def mode():
    return os.getenv("KHADIJA_BUDGET_MODE","sandbox").strip().lower()

def credentials():
    live=mode()=="live"
    key=os.getenv("STRIPE_BUDGET_LIVE_KEY" if live else "STRIPE_SECRET_KEY","").strip()
    secret=os.getenv("STRIPE_BUDGET_LIVE_WEBHOOK_SECRET" if live else "STRIPE_BUDGET_TEST_WEBHOOK_SECRET","").strip()
    if live:
        if (os.getenv("KHADIJA_BUDGET_LIVE_APPROVED")!="1" or not secret.startswith("whsec_")
                or not key.startswith(("sk_live_","rk_live_"))):
            return None
    elif mode()!="sandbox" or not key.startswith(("sk_test_","rk_test_")):
        return None
    return key,secret

def live_account(db,cid):
    return bool(db.run("SELECT 1 FROM budget_live_accounts WHERE cid=?",(cid,)).fetchone())

def sandbox_account(db,cid):
    return enrolled(db,cid) and not live_account(db,cid)

def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS budget_invites(
        cid TEXT PRIMARY KEY REFERENCES contractors(id) ON DELETE CASCADE, token TEXT UNIQUE NOT NULL)""")
    db.run("""CREATE TABLE IF NOT EXISTS budget_live_accounts(
        cid TEXT PRIMARY KEY REFERENCES budget_invites(cid) ON DELETE CASCADE)""")
    db.run("""CREATE TABLE IF NOT EXISTS budget_payments(
        cid TEXT REFERENCES budget_invites(cid) ON DELETE CASCADE, period TEXT NOT NULL,
        cents INTEGER NOT NULL, sid TEXT UNIQUE, paid INTEGER NOT NULL DEFAULT 0,
        attempt TEXT NOT NULL, PRIMARY KEY(cid,period))""")

    db.run("""CREATE TABLE IF NOT EXISTS budget_mail(
        cid TEXT PRIMARY KEY REFERENCES budget_invites(cid) ON DELETE CASCADE,
        state TEXT NOT NULL)""")

def invite(db,cid):
    import gmail_sender as gmail
    row=db.run("""SELECT c.contact_email,c.name,i.token FROM contractors c
                 JOIN budget_invites i ON i.cid=c.id WHERE c.id=?""",(cid,)).fetchone()
    sender=gmail.connection(db)
    if not sender or sender["mode"]!="active":
        return
    claim=db.run("""INSERT INTO budget_mail(cid,state) VALUES(?,?)
                  ON CONFLICT(cid) DO NOTHING RETURNING cid""",(cid,"Sending or unconfirmed")).fetchone()
    db.commit()
    if not claim:
        return
    live=live_account(db,cid)
    label="" if live else "[Demo] "
    notice=("This is a one-time USD payment for the current month. No automatic renewal." if live else
            "This is a demo. Use Stripe test data only. No money will move and there is no automatic renewal.")
    link="https://khadija-admin.onrender.com/budget/"+row["token"]
    try:
        gmail.send(gmail.unseal(sender),row["contact_email"].strip(),dict(
            subject=label+"Khadija | Choose your monthly roofing lead budget",
            body=f"""Welcome to Khadija, {row['name']}!

Choose your monthly budget and complete Stripe {"live" if live else "sandbox"} checkout using your private link.

{link}

{notice}
The budget covers the current UTC calendar month. After payment verification, staff can approve your listing.
Keep this link private. If you did not request onboarding, ignore this email."""))
    except gmail.ERRORS:
        return
    db.run("UPDATE budget_mail SET state=? WHERE cid=?",("Sent via Gmail",cid))
    db.commit()

def billing(db,cid,period):
    invite=db.run("SELECT token FROM budget_invites WHERE cid=?",(cid,)).fetchone()
    if not invite:
        return None
    history=db.run("SELECT period,cents,paid FROM budget_payments WHERE cid=? ORDER BY period DESC",(cid,)).fetchall()
    y,m=map(int,period.split("-"))
    return dict(live=live_account(db,cid),token=invite["token"],history=history,paid=bool(history and history[0]["period"]==period and history[0]["paid"]),
                renewal=f"{y+m//12}-{m%12+1:02d}-01")

def enrolled(db,cid):
    return db.run("SELECT 1 FROM budget_invites WHERE cid=?",(cid,)).fetchone() is not None

def payment(db,cid,period):
    return db.run("SELECT * FROM budget_payments WHERE cid=? AND period=?",(cid,period)).fetchone()

def blocked(db,cid):
    if not enrolled(db,cid):
        return False
    p=payment(db,cid,month())
    return mode()!=("live" if live_account(db,cid) else "sandbox") or not p or not p["paid"]

def confirm(db,p,s):
    live=live_account(db,p["cid"])
    if (mode()!=("live" if live else "sandbox") or
            (live and (getattr(s.metadata,"attempt",None)!=p["attempt"] or getattr(s.metadata,"purpose",None)!="monthly_budget"))):
        return False
    if not (s.id==p["sid"] and s.livemode is live and s.mode=="payment"
            and s.client_reference_id==p["cid"] and s.metadata.period==p["period"]
            and s.amount_total==p["cents"] and s.currency=="usd"
            and s.status=="complete" and s.payment_status=="paid"):
        return False
    changed=db.run("UPDATE budget_payments SET paid=1 WHERE sid=? AND paid=0 RETURNING cid",(s.id,)).fetchone()
    if not changed:
        existing=payment(db,p["cid"],p["period"])
        return bool(existing and existing["paid"] and existing["sid"]==s.id)
    if p["period"]==month():
        db.run("UPDATE contractors SET monthly_budget_cents=? WHERE id=?",(p["cents"],p["cid"]))
    db.commit()
    return True

def register(app,d):
    @app.post("/stripe/budget-webhook")
    def budget_event(legacy=False):
        import stripe
        keys=credentials()
        if legacy and mode()=="sandbox" and keys:
            keys=(keys[0],os.getenv("STRIPE_WEBHOOK_SECRET",""))
        if not keys or not keys[1].startswith("whsec_"):
            return "",503
        request.max_content_length=262144
        try:
            event=stripe.Webhook.construct_event(request.get_data(),request.headers.get("Stripe-Signature",""),keys[1])
            if event["type"] not in ("checkout.session.completed","checkout.session.expired"):
                return "",200
            s=event["data"]["object"]
            if not s.get("metadata") or s.metadata.get("purpose")!="monthly_budget":
                return "",200
            if event["livemode"] is not (mode()=="live") or s.livemode is not event["livemode"]:
                return "",400
            db=d()
            p=db.run("SELECT * FROM budget_payments WHERE sid=?",(s.id,)).fetchone()
            if not p:
                return ("",200) if event["type"].endswith(".expired") else ("",409)
            if (s.metadata.get("attempt")!=p["attempt"] or s.client_reference_id!=p["cid"]
                    or s.metadata.get("period")!=p["period"] or live_account(db,p["cid"])!=event["livemode"]):
                return "",400
            if event["type"]=="checkout.session.expired":
                if s.status!="expired":
                    return "",400
                db.run("DELETE FROM budget_payments WHERE sid=? AND paid=0",(s.id,))
                db.commit()
                return "",200
            return ("",200) if confirm(db,p,s) else ("",400)
        except (TypeError,ValueError,KeyError,AttributeError,stripe.SignatureVerificationError):
            return "",400

    @app.get("/api/contractors/funding")
    def funding():
        rows=d().run("""SELECT c.name,c.status,i.cid,i.token,CASE WHEN a.cid IS NULL THEN 0 ELSE 1 END AS live,p.cents,p.paid,m.state AS invitation
            FROM budget_invites i JOIN contractors c ON c.id=i.cid
            LEFT JOIN budget_live_accounts a ON a.cid=i.cid LEFT JOIN budget_mail m ON m.cid=i.cid LEFT JOIN budget_payments p ON p.cid=i.cid AND p.period=? ORDER BY c.name""",(month(),)).fetchall()
        return jsonify([dict(r,available=mode()==("live" if r["live"] else "sandbox")) for r in rows])

    @app.route("/budget/<token>",methods=["GET","POST"])
    def budget_checkout(token):
        db=d()
        c=db.run("""SELECT c.* FROM contractors c JOIN budget_invites i
                     ON i.cid=c.id WHERE i.token=?""",(token,)).fetchone()
        if not c:
            abort(404)
        cid,period=c["id"],month()
        live=live_account(db,cid)
        if mode()!=("live" if live else "sandbox"):
            return "This billing link is inactive. Contact Khadija support.",409
        p=payment(db,cid,period)
        # Short-lived sandbox rehearsal. Only the designated QA profile with a paid December receipt.
        if (not live and mode()=="sandbox" and period=="2026-12" and c["contact_email"]=="rooferskhadija@gmail.com"
                and c["slug"]=="khadija-qa-roofs-1225" and p and p["paid"]):
            period="2027-01"
            p=payment(db,cid,period)
        if request.method=="GET":
            return render_template_string(PAGE,c=c,p=p,period=period,live=live),200,{"Cache-Control":"no-store","X-Robots-Tag":"noindex"}
        if request.headers.get("X-Budget")!="checkout":
            abort(403)
        if p and p["paid"]:
            return jsonify(paid=True)
        keys=credentials()
        if not keys:
            return jsonify(error="Checkout disabled. Contact support."),503
        key=keys[0]
        body=request.get_json(silent=True) or {}
        if not isinstance(body,dict):
            abort(400)
        if live and (body.get("period")!=period or (not body.get("check") and body.get("accept") is not True)):
            return jsonify(error="Refresh and confirm the current monthly charge."),409
        if body.get("check") and (not p or not p["sid"]):
            return jsonify(paid=False)
        if p and not body.get("check") and str(body.get("amount"))!=str(p["cents"]//100):
            return jsonify(error="Amount changed. Refresh before checkout."),409
        if not p:
            amount=str(body.get("amount",""))
            if not re.fullmatch(r"[1-9][0-9]{0,5}",amount) or int(amount)*100<c["lead_price_cents"]:
                return jsonify(error="Choose whole dollars covering at least one lead."),400
            db.run("""INSERT INTO budget_payments(cid,period,cents,attempt) VALUES(?,?,?,?)
                      ON CONFLICT(cid,period) DO NOTHING""",(cid,period,int(amount)*100,secrets.token_hex(16)))
            db.commit()
            p=payment(db,cid,period)
            if p["cents"]!=int(amount)*100:
                return jsonify(error="Budget already selected. Refresh this page."),409
        db.commit()
        import stripe
        try:
            if p["sid"]:
                s=stripe.checkout.Session.retrieve(p["sid"],api_key=key)
                if confirm(db,p,s):
                    return jsonify(paid=True)
                if s.status=="expired":
                    db.run("DELETE FROM budget_payments WHERE sid=? AND paid=0",(p["sid"],))
                    db.commit()
                    return jsonify(refresh=True)
                if body.get("check"):
                    return jsonify(paid=False)
            else:
                extra={}
                if live:
                    y,m=map(int,period.split("-"))
                    end=int(datetime(y+m//12,m%12+1,1,tzinfo=timezone.utc).timestamp())
                    seconds=end-int(datetime.now(timezone.utc).timestamp())
                    if seconds<1900:
                        return jsonify(error="This UTC month is closing. Return next month."),409
                    if seconds<86400:
                        extra["expires_at"]=end-1
                url="https://khadija-admin.onrender.com/budget/"+token
                s=stripe.checkout.Session.create(api_key=key,idempotency_key="budget-"+p["attempt"],
                    mode="payment",payment_method_types=["card"],client_reference_id=cid,
                    metadata={"period":period,"attempt":p["attempt"],"purpose":"monthly_budget"},**extra,success_url=url+"?return=1",cancel_url=url,
                    line_items=[{"quantity":1,"price_data":{"currency":"usd","unit_amount":p["cents"],
                    "product_data":{"name":("Khadija lead budget " if live else "Khadija demo lead budget ")+period}}}])
                if s.livemode is not live:
                    abort(409)
                db.run("UPDATE budget_payments SET sid=? WHERE attempt=? AND sid IS NULL",(s.id,p["attempt"]))
                db.commit()
                saved=payment(db,cid,period)
                if not saved or saved["sid"]!=s.id:
                    return jsonify(error="Checkout changed. Please refresh."),409
            if s.livemode is live and s.status=="open" and s.url and s.url.startswith("https://checkout.stripe.com/"):
                return jsonify(url=s.url)
        except stripe.StripeError:
            return jsonify(error="Stripe unavailable. Check payment status before retrying."),502
        return jsonify(error="Payment unconfirmed. Check again shortly."),409

PAGE="""<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Monthly budget | Khadija</title>
<style>body{font:17px/1.55 system-ui;background:#eff5fa;color:#142d45;margin:7vh auto;padding:20px;max-width:550px}
main{background:white;padding:7%;border-radius:22px}button,input{font:inherit;padding:12px;border-radius:8px;border:1px solid #abc}
button{background:#2546aa;color:white;cursor:pointer}strong{color:#2952ac}input{width:85%}</style>
<main><strong>KHADIJA &nbsp; / &nbsp; STRIPE {{ "LIVE" if live else "SANDBOX" }}</strong><h1>{{c.name}}</h1>
<p>Monthly lead budget · {{period}} UTC<br>{{ "One real USD payment. No automatic renewal." if live else "One simulated payment. No real charge or automatic renewal." }}</p>
{% if p and p.paid %}<h2>Payment verified · ${{p.cents//100}}</h2>Staff can now activate your profile and create your landing page.
{% else %}<label>Budget in USD<input id="amount" type="number" min="1" step="1" value="{{p.cents//100 if p else (c.monthly_budget_cents+99)//100}}" {{'readonly' if p else ''}}></label>
<p>Each qualified lead uses ${{'%.2f'|format(c.lead_price_cents/100)}}. Your selection locks when checkout starts.</p>
{% if live %}<p><label><input type="checkbox" style="width:auto" id="accept"> I agree to pay the selected USD amount for this UTC calendar month only.</label></p>{% endif %}
<button onclick="pay(false)">Continue to Stripe</button> <button onclick="pay(true)">Check payment</button>
<p id="msg" role="status"></p><script>
async function pay(check){
const msg=document.querySelector('#msg');msg.textContent='Checking Stripe…';
try{const r=await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json','X-Budget':'checkout'},body:JSON.stringify({check,period:'{{period}}',accept:document.querySelector('#accept')?.checked,amount:document.querySelector('#amount').value})});
const j=await r.json();if(j.paid||j.refresh)location.replace(location.pathname);
else if(j.url)location.assign(j.url);else msg.textContent=j.error||'Payment pending.'}
catch{msg.textContent='Unable to verify. Please retry.'}}
if(location.search)pay(true)
</script>{% endif %}</main>"""

