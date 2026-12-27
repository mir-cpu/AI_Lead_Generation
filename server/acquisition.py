"""Organic campaign attribution and exclusive marketplace requests."""
import hashlib
import hmac
import json
import re
import uuid
from collections import Counter
from urllib.parse import urlencode

from flask import jsonify, request, redirect, render_template_string
import contractor_mail
import market_signals as signals
import delivery
import growth
from landing_pages import allow_quote, utc_now

CONSENT = ("I agree that One Call One Pro may store my request, contact me about it and share it "
           "with one matched roofing company for a quote, including if a match becomes available later. I request a one-time verification code by SMS. Message and data rates may apply.")


def init(db):
    signals.init(db)
    db.run("""CREATE TABLE IF NOT EXISTS campaigns(
        id TEXT PRIMARY KEY, area TEXT NOT NULL, service TEXT NOT NULL,
        medium TEXT NOT NULL, copy_text TEXT NOT NULL, created TEXT NOT NULL,
        approved INTEGER DEFAULT 0, visits INTEGER DEFAULT 0)""")
    db.run("""CREATE TABLE IF NOT EXISTS market_requests(
        id TEXT PRIMARY KEY, area TEXT NOT NULL, service TEXT NOT NULL,
        created TEXT NOT NULL, details TEXT, consent TEXT NOT NULL,
        campaign TEXT REFERENCES campaigns(id), lead_id TEXT UNIQUE REFERENCES leads(id) ON DELETE CASCADE)""")
    db.commit()


def inventory(db, lock=False):
    rows = db.run("""SELECT c.id,c.slug,c.monthly_budget_cents,c.lead_price_cents,
        c.services,c.service_areas,v.id AS vid,v.content_json
        FROM contractors c JOIN landing_pages p ON p.contractor_id=c.id
        JOIN landing_page_versions v ON v.landing_page_id=p.id
        WHERE c.status='active' AND p.status='published' AND v.is_published=1
        ORDER BY c.slug""" + (" FOR SHARE" if lock and db.pg else ""))
    used = delivery.summary(db, utc_now()[:7])
    for row in rows:
        page = json.loads(row["content_json"])
        services = sorted({s["name"] for s in page["services"]} &
                          {s.strip() for s in row["services"].split(",")})
        areas = set(page["service_areas"]) & {s.strip() for s in row["service_areas"].split(",")}
        if services and areas:
            room = row["monthly_budget_cents"] - used.get(row["id"], (0,))[0]
            yield dict(id=row["id"], vid=row["vid"], slug=row["slug"], company=page["company"],
                       services=services, areas=areas, ready=room >= row["lead_price_cents"] > 0)


def campaign(db, area, service, visit=False):
    key = request.values.get("campaign", "")
    if not key:
        return None
    args = (key, area, service)
    where = " WHERE id=? AND area=? AND service=? AND approved=1"
    if visit:
        found = db.run("UPDATE campaigns SET visits=visits+1" + where, args).rowcount
        db.commit()
    else:
        found = db.run("SELECT id FROM campaigns" + where, args).fetchone()
    return key if found else None


def assign(db, item):
    pool = [c for c in inventory(db, True) if c["ready"] and item["area"] in c["areas"]
            and item["service"] in c["services"]]
    if not pool:
        return False
    history = {r["contractor_id"]: (r["n"], r["last_at"]) for r in db.run("""
        SELECT contractor_id,COUNT(*) AS n,MAX(l.created_at) AS last_at
        FROM leads l JOIN market_requests m ON m.lead_id=l.id
        WHERE l.created_at>=? GROUP BY contractor_id""", (utc_now()[:7]+'-01',))}
    winner = min(pool, key=lambda c: (history.get(c["id"], (0, "")), c["slug"]))
    data = json.loads(item["details"])
    now, lid, cid = utc_now(), str(uuid.uuid4()), winner["id"]
    db.run("""INSERT INTO leads(id,contractor_id,customer_name,city,service,created_at)
              VALUES(?,?,?,'',?,?)""", (lid,cid,data["name"],item["service"],now))
    db.run("""INSERT INTO quote_details(lead_id,version_id,email,phone,zip,message,fingerprint)
              VALUES(?,?,?,?,?,?,?)""", (lid,winner["vid"],data["email"],data["phone"],
              item["area"],data["message"],item["id"]))
    db.run("INSERT INTO quote_permissions(lead_id,captured_at,wording) VALUES(?,?,?)",
           (lid,item["created"],item["consent"]))
    db.run("UPDATE market_requests SET lead_id=?,details=NULL WHERE id=?", (lid,item["id"]))
    delivery.prepare(db,lid,cid,now)
    growth.count(db,cid,"quote",winner["vid"])
    return True


def serialize(db):
    db.run("SELECT pg_advisory_xact_lock(3724112)" if db.pg else "BEGIN IMMEDIATE")


def overview(db):
    capacity = Counter((area,s) for c in inventory(db) if c["ready"]
                       for area in c["areas"] for s in c["services"])
    campaigns = []
    stats = Counter()
    visits = Counter()
    generated={r["id"]:r for r in db.run("SELECT * FROM market_drafts").fetchall()}
    for row in db.run("""SELECT c.*, COUNT(m.id) AS requests,
        COUNT(m.lead_id) AS matches, SUM(CASE WHEN r.lead_id IS NULL THEN 0 ELSE 1 END) AS qualified
        FROM campaigns c LEFT JOIN (
            SELECT id,lead_id,campaign FROM market_requests UNION ALL
            SELECT lead_id AS id,lead_id,campaign FROM quote_sources
        ) m ON m.campaign=c.id
        LEFT JOIN lead_reservations r ON r.lead_id=m.lead_id
        GROUP BY c.id ORDER BY c.created DESC"""):
        c = dict(row)
        info=generated.get(c["id"])
        if info:
            if info["dismissed"]:
                continue
            c["reason"]=info["reason"]
        pair = c["area"], c["service"]
        if c["approved"]:
            c["link"] = "/find-roofers?" + urlencode(dict(zip=c["area"],service=c["service"],
                campaign=c["id"],utm_medium=c["medium"])) + "#results"
            visits[pair] += c["visits"]
            stats[pair] += c["matches"]
        campaigns.append(c)
    # Beta(1,9) prior. Count at most one conversion per observed visit.
    def score(pair):
        return (1+min(stats[pair],visits[pair])) / (10+visits[pair])
    opportunities = [dict(area=p[0],service=p[1],count=capacity[p],views=visits[p],
                          matches=stats[p]) for p in sorted(capacity,key=lambda p:(-score(p),-capacity[p],p))]
    pending = [dict(r) for r in db.run("""SELECT id,area,service,created FROM market_requests
                                         WHERE lead_id IS NULL ORDER BY created""")]
    distribution = db.run("SELECT result,checked FROM search_distribution WHERE id=1").fetchone()
    import organic
    import guide_content
    metrics = organic.report(db)
    return jsonify(signals=json.loads(signals.get(db,"report") or "{}"),connected=bool(signals.get(db,signals.SEARCH_KEY)),running=signals.LOCK.locked(),faqs=guide_content.queue(organic.catalog(db),metrics),guides=metrics,distribution=dict(distribution),opportunities=opportunities,campaigns=campaigns,pending=pending)


def register(app,d,current):
    @app.after_request
    def background_scan(response):
        if response.status_code<400 and request.path!="/healthz":
            signals.wake(app,d)
        return response

    app.jinja_env.globals["match_consent"] = CONSENT+" "+contractor_mail.MATCH_NOTICE

    @app.post("/match-request")
    def match_request():
        import lead_quality
        request.max_content_length=360000
        db = d()
        if not allow_quote(db):
            return "Too many requests. Please try later.", 429
        f = request.form
        data = {k:f.get(k,"").strip() for k in ("name","email","phone","message")}
        phone = re.sub(r"[ ().+-]", "", data["phone"])
        area, service = f.get("zip",""), f.get("service","")
        if (f.get("agree")!="yes" or not re.fullmatch("[0-9]{5}",area)
            or not re.fullmatch(r"1?[0-9]{10}",phone)
            or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",data["email"])
            or not data["message"] or not data["name"] or any("\x00" in v for v in [*data.values(),area,service])
            or any(len(data[k])>limit for k,limit in dict(name=100,email=200,phone=30,message=1000).items())
            or service not in {s for c in inventory(db) for s in c["services"]}):
            return "Check your contact details, service, ZIP and consent. Go back and try again.",400
        try:
            intake=lead_quality.parse(f)
        except ValueError as e:
            return str(e)+" Go back and check your entries.",400
        now = utc_now()
        key = hashlib.sha256(json.dumps([now[:10],area,service,phone[-10:],data["email"].lower()]).encode()).hexdigest()
        serialize(db)
        added = db.run("""INSERT INTO market_requests(id,area,service,created,details,consent,campaign)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
            (key,area,service,now,json.dumps(data),CONSENT+(" "+contractor_mail.MATCH_NOTICE if f.get("email_share")=="v1" else ""),campaign(db,area,service)))
        item = db.run("SELECT * FROM market_requests WHERE id=?", (key,)).fetchone()
        import organic
        slug = organic.source(service)
        if added.rowcount and slug:
            db.run("INSERT INTO guide_requests(request_id,guide) VALUES(?,?)",(key,slug))
        import contact_check
        if added.rowcount:
            lead_quality.record(db,key,intake,data,area)
        ref=contact_check.begin(db,key) if added.rowcount else None
        matched = assign(db,item) if added.rowcount else bool(item["lead_id"])
        db.commit()
        if ref:
            response=redirect("/match-received" if matched else "/match-waiting",303)
            response.set_cookie("quote_ref",ref,max_age=300,httponly=True,samesite="Lax",secure=request.is_secure)
            return response
        return redirect("/match-received" if matched else "/match-waiting",303)

    @app.get("/match-received")
    @app.get("/match-waiting")
    def receipt():
        ref=request.cookies.get("quote_ref","")
        if re.fullmatch("[A-Za-z0-9_-]{32}",ref):
            response=redirect("/confirm-quote#"+ref,303)
            response.delete_cookie("quote_ref")
            return response
        return render_template_string("""<!doctype html><meta name="viewport" content="width=device-width">
        <title>Request received | One Call One Pro</title><main style="font:18px/1.6 system-ui;color:#123e39;max-width:520px;margin:12vh auto;padding:24px">
        One Call One Pro · ROOFING<h1>Request received</h1>
        {% if waiting %}No company is available for this request yet. We saved it for review if coverage opens up.
        {% else %}We matched your request with one roofing company. Our team will review it before delivery.{% endif %}
        <p>No appointment has been booked.</p><a href="/">Return to the directory</a></main>""",
        waiting=request.path.endswith("waiting"))

    @app.route("/api/acquisition",methods=["GET","POST"])
    def center():
        user = current()
        if not user:
            return jsonify(error="Sign in first"),401
        db = d()
        if request.method=="GET":
            return overview(db)
        if not hmac.compare_digest(request.headers.get("X-CSRF-Token","").encode(),user["csrf"].encode()):
            return jsonify(error="Forbidden"),403
        body = request.get_json(silent=True)
        if not isinstance(body,dict) or not all(isinstance(v,str) and "\x00" not in v for v in body.values()):
            return jsonify(error="Invalid action"),400
        action,key = body.get("action"),body.get("id","")
        if action=="connect_search":
            return signals.connect(db,user)
        if action=="scan":
            signals.wake(app,d,True)
            return jsonify(ok=True)
        if action=="dismiss":
            db.run("UPDATE market_drafts SET dismissed=1 WHERE id=? AND id IN (SELECT id FROM campaigns WHERE approved=0)",(key,))
        elif action in ("publish_faq","withdraw_faq"):
            import guide_content, organic
            if not guide_content.review(db,organic.catalog(db),key,body.get("revision"),
                                        user["email"],utc_now(),action=="publish_faq"):
                return jsonify(error="Coverage changed. Refresh and review the new draft."),409
        elif action=="draft":
            area,service,medium = (body.get(k) for k in ("area","service","medium"))
            if medium not in ("social","organic","referral") or not any(
                    c["ready"] and area in c["areas"] and service in c["services"] for c in inventory(db)):
                return jsonify(error="Check current coverage"),409
            tip = ("Include when the leak started and where you see water." if "repair" in service.lower()
                   else "Include your roof’s approximate age and the work you have in mind.")
            copy = f"Looking for {service.lower()} in {area}? {tip} Browse local roofing companies or ask One Call One Pro to match you with one for a quote."
            db.run("INSERT INTO campaigns(id,area,service,medium,copy_text,created) VALUES(?,?,?,?,?,?)",
                   (str(uuid.uuid4()),area,service,medium,copy,utc_now()))
        elif action=="approve":
            serialize(db)
            item=db.run("SELECT area,service FROM campaigns WHERE id=?",(key,)).fetchone()
            if not item or (item["area"],item["service"]) not in signals.coverage(db):
                return jsonify(error="No eligible contractor for this market"),409
            db.run("UPDATE campaigns SET approved=1 WHERE id=? AND NOT EXISTS (SELECT 1 FROM market_drafts WHERE id=? AND dismissed=1)", (key,key))
        elif action in ("retry","remove"):
            serialize(db)
            item = db.run("SELECT * FROM market_requests WHERE id=? AND lead_id IS NULL",(key,)).fetchone()
            if not item:
                return jsonify(error="Already handled"),409
            if action=="remove":
                db.run("DELETE FROM market_requests WHERE id=?", (key,))
            elif not assign(db,item):
                return jsonify(error="Still waiting for eligible coverage"),409
        else:
            return jsonify(error="Unknown action"),400
        db.commit()
        return jsonify(ok=True)

