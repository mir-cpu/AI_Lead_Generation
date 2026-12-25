"""Homeowner directory and single-contractor workspace."""
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import datetime, timezone
from flask import abort, redirect, render_template, request, url_for


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS portal_access(
        cid TEXT PRIMARY KEY REFERENCES contractors(id) ON DELETE CASCADE,
        digest TEXT UNIQUE NOT NULL, phase TEXT NOT NULL,
        expires DOUBLE PRECISION NOT NULL, csrf TEXT NOT NULL)""")
    db.run("""CREATE TABLE IF NOT EXISTS portal_progress(
        lead_id TEXT PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
        stage TEXT NOT NULL)""")
    db.run("""CREATE TABLE IF NOT EXISTS portal_credentials(
        cid TEXT PRIMARY KEY REFERENCES contractors(id) ON DELETE CASCADE,
        email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL)""")
    db.commit()


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def directory(db):
    zipcode = request.args.get("zip", "").strip()
    service = request.args.get("service", "").strip()
    options, results = set(), []
    valid = bool(re.fullmatch("[0-9]{5}", zipcode))
    import acquisition
    listings = list(acquisition.inventory(db))
    for row in listings:
        options.update(row["services"])
        if valid and zipcode in row["areas"] and (not service or service in row["services"]):
            company = row["company"]
            results.append(dict(name=company["name"],logo=company.get("logo"),tagline=company.get("tagline"),
                                services=row["services"],slug=row["slug"]))
    tracked = acquisition.campaign(db,zipcode,service,True)
    import organic
    import local_search
    cities = {} if "zip" in request.args else local_search.markets(db)["cities"]
    featured = [] if "zip" in request.args else organic.featured(db)
    return render_template("market.html",featured=featured,cities=cities,listings=listings, public_root=organic.origin(), guide=organic.source(service), options=sorted(options), tracked=tracked,
                           results=results, zipcode=zipcode[:5], service=service,
                           searched="zip" in request.args, valid=valid)


def register(app, d, current, limited, secure, hash_pw, check_pw, dummy):
    @app.get("/privacy")
    def privacy_notice():
        return render_template("privacy.html")

    @app.get("/terms")
    def marketplace_terms():
        return render_template("terms.html")

    @app.get("/")
    @app.get("/find-roofers")
    def find_roofers():
        return directory(d())

    @app.get("/api/contractors/<cid>/portal")
    def access_status(cid):
        if not current():
            abort(401)
        db=d()
        account=db.run("SELECT 1 FROM portal_credentials WHERE cid=?",(cid,)).fetchone()
        pending=db.run("SELECT 1 FROM portal_access WHERE cid=? AND phase='invite' AND expires>?",
                       (cid,time.time())).fetchone()
        return {"status":"Password created" if account else
                "Setup code issued" if pending else "Setup needed"}

    @app.post("/api/contractors/<cid>/portal")
    def access(cid):
        admin = current()
        if not admin:
            abort(401)
        if not hmac.compare_digest(request.headers.get("X-CSRF-Token","").encode(), admin["csrf"].encode()):
            abort(403)
        body = request.get_json(silent=True)
        if body not in ({"action":"issue"}, {"action":"revoke"}):
            return {"error":"Choose issue or revoke."}, 400
        db = d()
        c = lock_company(db,cid)
        if not c:
            abort(404)
        issue = body["action"] == "issue"
        if issue and c["status"] != "active":
            return {"error":"Activate the contractor first."}, 409
        email = c["contact_email"].strip().lower()
        if issue and (not email or db.run(
                "SELECT cid FROM portal_credentials WHERE email=? AND cid<>?",(email,cid)).fetchone()):
            return {"error":"Save a distinct business email for this contractor first."},409
        db.run("DELETE FROM portal_credentials WHERE cid=?", (cid,))
        db.run("DELETE FROM portal_access WHERE cid=?", (cid,))
        if issue:
            code = secrets.token_urlsafe(24)
            db.run("INSERT INTO portal_access VALUES(?,?,?,?,?)",
                   (cid,digest(code),"invite",time.time()+900,secrets.token_urlsafe(24)))
        db.run("INSERT INTO audit VALUES(?,?,?,?)",
               (time.time(),admin["email"],"portal_"+body["action"]+" "+cid,request.remote_addr))
        db.commit()
        return {"code":code,"email":email} if issue else {"revoked":True}

    def lock_company(db,cid):
        if not db.pg:
            db.run("BEGIN IMMEDIATE")
        return db.run("SELECT status,contact_email FROM contractors WHERE id=?"+
                      (" FOR UPDATE" if db.pg else ""), (cid,)).fetchone()

    @app.get("/portal/setup")
    def setup_page():
        return render_template("access.html",screen="setup")

    @app.post("/portal/setup")
    @app.post("/portal/sign-in")
    def sign_in():
        db = d()
        if request.headers.get("X-Portal") != "login":
            abort(403)
        email = request.form.get("email","").strip().lower()
        password = request.form.get("password","")
        if limited(db,"portal:"+request.remote_addr) or limited(db,"portal-email:"+digest(email)):
            return {"error":"Too many attempts. Try again in five minutes."},429
        setup = request.path == "/portal/setup"
        invalid = ({"error":"Check your business email and setup code. Codes expire after 15 minutes."
                    if setup else "Sign-in failed. Check your business email and password."},401)
        if not email or not email.isascii() or "\x00" in email or len(password)>128:
            return invalid
        if setup:
            if len(password.strip()) < 15 or password != request.form.get("confirm"):
                return {"error":"Enter the same password twice, with at least 15 characters."},400
            invite = digest(request.form.get("code","").strip())
            row = db.run("""SELECT cid FROM portal_access
                WHERE digest=? AND phase='invite' AND expires>?""",(invite,time.time())).fetchone()
            if not row:
                return invalid
            encoded = hash_pw(password)
        else:
            row = db.run("SELECT cid,password_hash FROM portal_credentials WHERE email=?",(email,)).fetchone()
            if not check_pw(password,row["password_hash"] if row else dummy) or not row:
                return invalid
        cid = row["cid"]
        company = lock_company(db,cid)
        if not company or company["status"]!="active" or company["contact_email"].strip().lower()!=email:
            return invalid
        now = time.time()
        if setup:
            used = db.run("""DELETE FROM portal_access WHERE cid=? AND phase='invite'
                              AND digest=? AND expires>?""",(cid,invite,now))
            if not used.rowcount:
                return invalid
            if not db.run("""INSERT INTO portal_credentials(cid,email,password_hash)
                             VALUES(?,?,?) ON CONFLICT DO NOTHING""",(cid,email,encoded)).rowcount:
                return {"error":"Contact your administrator to check the business email."},409
        else:
            # Recheck after locking so a concurrent reset cannot restore revoked access.
            if not db.run("SELECT 1 FROM portal_credentials WHERE cid=? AND email=? AND password_hash=?",
                          (cid,email,row["password_hash"])).fetchone():
                return invalid
            db.run("DELETE FROM portal_access WHERE cid=?", (cid,))
        token = secrets.token_urlsafe(32)
        db.run("INSERT INTO portal_access VALUES(?,?,?,?,?)",
               (cid,digest(token),"session",now+3600,secrets.token_urlsafe(24)))
        db.run("INSERT INTO audit VALUES(?,?,?,?)",
               (now,email,("portal_setup " if setup else "portal_login ")+cid,request.remote_addr))
        db.commit()
        response = app.json.response(ok=True)
        response.set_cookie("roof_session",token,max_age=3600,secure=secure,httponly=True,
                            samesite="Strict",path="/portal")
        return response

    stages = ("New","Contacted","Appointment booked","Won","Lost")

    @app.route("/portal", methods=["GET","POST"])
    def portal():
        db = d()
        key = digest(request.cookies.get("roof_session",""))
        c = db.run("""SELECT c.*,a.csrf FROM portal_access a JOIN contractors c ON c.id=a.cid
            WHERE a.digest=? AND a.phase='session' AND a.expires>? AND c.status='active'""",
            (key,time.time())).fetchone()
        if not c:
            return render_template("access.html",screen="login")
        cid = c["id"]
        eligible = """FROM leads l JOIN lead_reservations r ON r.lead_id=l.id
            AND r.contractor_id=l.contractor_id JOIN quote_details q ON q.lead_id=l.id
            WHERE l.contractor_id=? AND l.status IN ('Qualified','Contacted','Converted','Closed','Lost')"""
        if request.method=="POST":
            if not hmac.compare_digest(request.form.get("csrf","").encode(),c["csrf"].encode()):
                abort(403)
            if "logout" in request.form:
                db.run("DELETE FROM portal_access WHERE digest=?", (key,))
                db.commit()
                response = redirect("/portal",303)
                response.delete_cookie("roof_session",path="/portal")
                return response
            stage = request.form.get("stage")
            if stage not in stages:
                abort(400)
            changed = db.run("INSERT INTO portal_progress(lead_id,stage) SELECT l.id,? "+eligible+
                " AND l.id=? ON CONFLICT(lead_id) DO UPDATE SET stage=excluded.stage",
                (stage,cid,request.form.get("lead")))
            if not changed.rowcount:
                abort(404)
            db.commit()
            return redirect("/portal",303)
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        totals = db.run("""SELECT COALESCE(SUM(r.amount_cents),0) AS used,
            COALESCE(SUM(s.amount_cents),0) AS paid FROM lead_reservations r
            LEFT JOIN stripe_receipts s ON s.lead_id=r.lead_id
            WHERE r.contractor_id=? AND r.month=?""",(cid,month)).fetchone()
        leads = db.run("""SELECT l.id,l.customer_name,l.service,l.created_at,q.phone,q.email,
            q.zip,q.message,r.amount_cents,p.stage,a.starts,a.state,b.state AS payment,b.checkout_url """+
            eligible.replace("WHERE l.contractor_id", """LEFT JOIN portal_progress p ON p.lead_id=l.id
            LEFT JOIN appointments a ON a.lead_id=l.id AND a.cid=l.contractor_id
            LEFT JOIN contractor_actions b ON b.lead_id=l.id AND b.kind='checkout'
            WHERE l.contractor_id""")+" ORDER BY l.created_at DESC",(cid,)).fetchall()
        import budget
        return render_template("access.html",screen="portal",billing=budget.billing(db,cid,month),c=c,leads=leads,stages=stages,
            month=month,totals=totals,remaining=max(0,c["monthly_budget_cents"]-totals["used"]))
