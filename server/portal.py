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
    db.commit()


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def directory(db):
    zipcode = request.args.get("zip", "").strip()
    service = request.args.get("service", "").strip()
    options, results = set(), []
    valid = bool(re.fullmatch("[0-9]{5}", zipcode))
    rows = db.run("""SELECT c.slug,c.services,c.service_areas,v.content_json
        FROM contractors c JOIN landing_pages p ON p.contractor_id=c.id
        JOIN landing_page_versions v ON v.landing_page_id=p.id
        WHERE c.status='active' AND p.status='published' AND v.is_published=1
        ORDER BY c.slug""")
    for row in rows:
        page = json.loads(row["content_json"])
        services = sorted({s["name"] for s in page["services"]} &
                          {s.strip() for s in row["services"].split(",")})
        areas = set(page["service_areas"]) & {s.strip() for s in row["service_areas"].split(",")}
        if not areas or not services:
            continue
        options.update(services)
        if valid and zipcode in areas and (not service or service in services):
            results.append(dict(name=page["company"]["name"], tagline=page["company"].get("tagline"),
                                services=services, slug=row["slug"]))
    return render_template("market.html", options=sorted(options),
                           results=results, zipcode=zipcode[:5], service=service,
                           searched="zip" in request.args, valid=valid)


def register(app, d, current, limited, secure):
    @app.get("/")
    @app.get("/find-roofers")
    def find_roofers():
        return directory(d())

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
        c = db.run("SELECT status FROM contractors WHERE id=?", (cid,)).fetchone()
        if not c:
            abort(404)
        issue = body["action"] == "issue"
        if issue and c["status"] != "active":
            return {"error":"Activate the contractor first."}, 409
        db.run("DELETE FROM portal_access WHERE cid=?", (cid,))
        if issue:
            code = secrets.token_urlsafe(24)
            db.run("INSERT INTO portal_access VALUES(?,?,?,?,?)",
                   (cid,digest(code),"invite",time.time()+900,secrets.token_urlsafe(24)))
        db.run("INSERT INTO audit VALUES(?,?,?,?)",
               (time.time(),admin["email"],"portal_"+body["action"]+" "+cid,request.remote_addr))
        db.commit()
        return {"code":code} if issue else {"revoked":True}

    @app.post("/portal/sign-in")
    def sign_in():
        db = d()
        if request.headers.get("X-Portal") != "login":
            abort(403)
        if limited(db, "portal:"+request.remote_addr):
            return {"error":"Too many attempts. Try again in five minutes."}, 429
        token = secrets.token_urlsafe(32)
        now = time.time()
        changed = db.run("""UPDATE portal_access SET digest=?,phase='session',expires=?
            WHERE digest=? AND phase='invite' AND expires>? AND cid IN
            (SELECT id FROM contractors WHERE status='active')""",
            (digest(token),now+3600,digest(request.form.get("code","").strip()),now))
        if not changed.rowcount:
            return {"error":"Invalid or expired code. Ask your administrator for a new one."}, 401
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
            q.zip,q.message,r.amount_cents,p.stage,a.starts,a.state,b.state AS payment """+
            eligible.replace("WHERE l.contractor_id", """LEFT JOIN portal_progress p ON p.lead_id=l.id
            LEFT JOIN appointments a ON a.lead_id=l.id AND a.cid=l.contractor_id
            LEFT JOIN contractor_actions b ON b.lead_id=l.id AND b.kind='checkout'
            WHERE l.contractor_id""")+" ORDER BY l.created_at DESC",(cid,)).fetchall()
        return render_template("access.html",screen="portal",c=c,leads=leads,stages=stages,
            month=month,totals=totals,remaining=max(0,c["monthly_budget_cents"]-totals["used"]))
