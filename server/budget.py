"""First-month and renewal checkout for sandbox contractors only."""
import os, secrets, re
from datetime import datetime, timezone
from flask import request, jsonify, render_template_string, abort

def month():
    return datetime.now(timezone.utc).strftime("%Y-%m")

def enabled():
    return os.getenv("RENDER_EXTERNAL_HOSTNAME")=="khadija-admin.onrender.com" or os.getenv("KHADIJA_PREPAID_SANDBOX")=="1"

def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS budget_invites(
        cid TEXT PRIMARY KEY REFERENCES contractors(id) ON DELETE CASCADE, token TEXT UNIQUE NOT NULL)""")
    db.run("""CREATE TABLE IF NOT EXISTS budget_payments(
        cid TEXT REFERENCES budget_invites(cid) ON DELETE CASCADE, period TEXT NOT NULL,
        cents INTEGER NOT NULL, sid TEXT UNIQUE, paid INTEGER NOT NULL DEFAULT 0,
        attempt TEXT NOT NULL, PRIMARY KEY(cid,period))""")

def enrolled(db,cid):
    return db.run("SELECT 1 FROM budget_invites WHERE cid=?",(cid,)).fetchone() is not None

def payment(db,cid,period):
    return db.run("SELECT * FROM budget_payments WHERE cid=? AND period=?",(cid,period)).fetchone()

def blocked(db,cid):
    if not enrolled(db,cid):
        return False
    p=payment(db,cid,month())
    return not p or not p["paid"]

def confirm(db,p,s):
    if not (s.id==p["sid"] and s.livemode is False and s.mode=="payment"
            and s.client_reference_id==p["cid"] and s.metadata.period==p["period"]
            and s.amount_total==p["cents"] and s.currency=="usd"
            and s.status=="complete" and s.payment_status=="paid"):
        return False
    db.run("UPDATE budget_payments SET paid=1 WHERE sid=?",(s.id,))
    if p["period"]==month():
        db.run("UPDATE contractors SET monthly_budget_cents=? WHERE id=?",(p["cents"],p["cid"]))
    db.commit()
    return True

def register(app,d):
    @app.get("/api/contractors/funding")
    def funding():
        rows=d().run("""SELECT c.name,c.status,i.cid,i.token,p.cents,p.paid
            FROM budget_invites i JOIN contractors c ON c.id=i.cid
            LEFT JOIN budget_payments p ON p.cid=i.cid AND p.period=? ORDER BY c.name""",(month(),)).fetchall()
        return jsonify([dict(r) for r in rows])

    @app.route("/budget/<token>",methods=["GET","POST"])
    def budget_checkout(token):
        db=d()
        c=db.run("""SELECT c.* FROM contractors c JOIN budget_invites i
                     ON i.cid=c.id WHERE i.token=?""",(token,)).fetchone()
        if not c:
            abort(404)
        cid,period=c["id"],month()
        p=payment(db,cid,period)
        if request.method=="GET":
            return render_template_string(PAGE,c=c,p=p,period=period),200,{"Cache-Control":"no-store","X-Robots-Tag":"noindex"}
        if request.headers.get("X-Budget")!="checkout":
            abort(403)
        if p and p["paid"]:
            return jsonify(paid=True)
        key=os.getenv("STRIPE_SECRET_KEY","").strip()
        if not key.startswith(("sk_test_","rk_test_")):
            return jsonify(error="Stripe sandbox key required. Live payments disabled."),503
        body=request.get_json(silent=True) or {}
        if not p:
            if body.get("check"):
                return jsonify(paid=False)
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
                url="https://khadija-admin.onrender.com/budget/"+token
                s=stripe.checkout.Session.create(api_key=key,idempotency_key="budget-"+p["attempt"],
                    mode="payment",payment_method_types=["card"],client_reference_id=cid,
                    metadata={"period":period},success_url=url+"?return=1",cancel_url=url,
                    line_items=[{"quantity":1,"price_data":{"currency":"usd","unit_amount":p["cents"],
                    "product_data":{"name":"Khadija demo lead budget "+period}}}])
                if s.livemode is not False:
                    abort(409)
                db.run("UPDATE budget_payments SET sid=? WHERE attempt=? AND sid IS NULL",(s.id,p["attempt"]))
                db.commit()
            if s.livemode is False and s.status=="open" and s.url and s.url.startswith("https://checkout.stripe.com/"):
                return jsonify(url=s.url)
        except stripe.StripeError:
            return jsonify(error="Stripe unavailable. Check the sandbox key and retry."),502
        return jsonify(error="Payment unconfirmed. Check again shortly."),409

PAGE="""<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Monthly budget | Khadija</title>
<style>body{font:17px/1.55 system-ui;background:#eff5fa;color:#142d45;margin:7vh auto;padding:20px;max-width:550px}
main{background:white;padding:7%;border-radius:22px}button,input{font:inherit;padding:12px;border-radius:8px;border:1px solid #abc}
button{background:#2546aa;color:white;cursor:pointer}strong{color:#2952ac}input{width:85%}</style>
<main><strong>KHADIJA &nbsp; / &nbsp; STRIPE SANDBOX</strong><h1>{{c.name}}</h1>
<p>Monthly lead budget · {{period}} UTC<br>One simulated payment. No real charge or automatic renewal.</p>
{% if p and p.paid %}<h2>Payment verified · ${{p.cents//100}}</h2>Staff can now activate your profile and create your landing page.
{% else %}<label>Budget in USD<input id="amount" type="number" min="1" step="1" value="{{p.cents//100 if p else (c.monthly_budget_cents+99)//100}}" {{'readonly' if p else ''}}></label>
<p>Each qualified lead uses ${{'%.2f'|format(c.lead_price_cents/100)}}. Your selection locks when checkout starts.</p>
<button onclick="pay(false)">Continue to Stripe</button> <button onclick="pay(true)">Check payment</button>
<p id="msg" role="status"></p><script>
async function pay(check){
const msg=document.querySelector('#msg');msg.textContent='Checking Stripe…';
try{const r=await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json','X-Budget':'checkout'},body:JSON.stringify({check,amount:document.querySelector('#amount').value})});
const j=await r.json();if(j.paid||j.refresh)location.replace(location.pathname);
else if(j.url)location.assign(j.url);else msg.textContent=j.error||'Payment pending.'}
catch{msg.textContent='Unable to verify. Please retry.'}}
if(location.search)pay(true)
</script>{% endif %}</main>"""

