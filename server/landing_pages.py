import contractor_mail
import showcase, contact_check, lead_quality
import json
import provider_metrics
import appointments
import growth
from delivery import init_delivery, register_delivery, prepare
import ai_copy
import uuid
import re
from datetime import datetime, timezone

from flask import (
    jsonify, request, render_template,
    abort, redirect
)
import hmac


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def init_landing_pages(db):
    lead_quality.init(db)
    showcase.init(db)
    contact_check.init(db)
    init_delivery(db)
    growth.init(db)
    db.run("""CREATE TABLE IF NOT EXISTS quote_throttle(
        bucket TEXT PRIMARY KEY, expires DOUBLE PRECISION NOT NULL, hits INTEGER NOT NULL)""")
    db.run("""CREATE TABLE IF NOT EXISTS quote_permissions(
        lead_id TEXT PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
        captured_at TEXT NOT NULL, wording TEXT NOT NULL)""")
    db.run("CREATE INDEX IF NOT EXISTS leads_by_date ON leads(created_at DESC,id)")

    db.run("""
        CREATE TABLE IF NOT EXISTS landing_pages (
            id TEXT PRIMARY KEY,
            contractor_id TEXT NOT NULL UNIQUE
                REFERENCES contractors(id),
            template_key TEXT NOT NULL DEFAULT 'roofing',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK(status IN ('draft', 'published', 'archived')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)

    db.run("""
        CREATE TABLE IF NOT EXISTS landing_page_versions (
            id TEXT PRIMARY KEY,
            landing_page_id TEXT NOT NULL
                REFERENCES landing_pages(id),
            version INTEGER NOT NULL CHECK(version > 0),
            content_json TEXT NOT NULL,
            schema_version INTEGER NOT NULL DEFAULT 1,
            generation_method TEXT NOT NULL DEFAULT 'automatic',
            is_published INTEGER NOT NULL DEFAULT 0
                CHECK(is_published IN (0, 1)),
            created_at TEXT NOT NULL,
            UNIQUE(landing_page_id, version)
        )
    """)

    db.run("""
        CREATE UNIQUE INDEX IF NOT EXISTS
        one_published_landing_version
        ON landing_page_versions(landing_page_id)
        WHERE is_published = 1
    """)

    db.run("""CREATE TABLE IF NOT EXISTS quote_details (
        lead_id TEXT PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
        version_id TEXT NOT NULL REFERENCES landing_page_versions(id),
        email TEXT NOT NULL, phone TEXT NOT NULL, zip TEXT NOT NULL,
        message TEXT NOT NULL, fingerprint TEXT UNIQUE NOT NULL
    )""")
    db.commit()


def consent_text(company,share=True):
    return f"I agree that One Call One Pro and {company} may contact me about this request. I request a one-time verification code by SMS. Message and data rates may apply." + (" "+contractor_mail.NOTICE if share else "")


def allow_quote(db):
    import hashlib, time
    now = time.time()
    window = int(now // 300)
    key = hashlib.sha256(f"{window}:{request.remote_addr}".encode()).hexdigest()
    db.run("DELETE FROM quote_throttle WHERE expires<=?",(now,))
    hits = db.run("""INSERT INTO quote_throttle(bucket, expires, hits) VALUES(?,?,1)
                   ON CONFLICT(bucket) DO UPDATE SET hits=quote_throttle.hits+1
                   RETURNING hits""",(key,(window+1)*300)).fetchone()["hits"]
    db.commit()
    return hits <= 20


def safe_color(value, default):
    if re.fullmatch(r'#[0-9a-fA-F]{6}', value or ''):
        return value
    return default


def generate_content(contractor):

    c = dict(contractor)

    services = [
        service.strip()
        for service in c['services'].split(',')
        if service.strip()
    ]

    service_areas = [
        area.strip()
        for area in c['service_areas'].split(',')
        if area.strip()
    ]

    return {
        "company": {
            "name": c["name"],
            "slug": c["slug"],
            "license": c["license"],
            "tagline": c["tagline"],
            "logo": ("/static/roofers/"+c["slug"]+".png"
                     if c["slug"] in ("moran","abrc") and c.get("logo_url") ==
                     "https://khadija-admin.onrender.com/static/roofers/"+c["slug"]+".png" else "")
        },

        "branding": {
            "primary_color": safe_color(
                c["primary_color"], "#0f2a4a"
            ),
            "secondary_color": safe_color(
                c["secondary_color"], "#c9962b"
            )
        },

        "contact": {
            "phone": c["contact_phone"],
            "email": c["contact_email"]
        },

        "hero": {
            "headline": f"Roofing Services by {c['name']}",
            "subheadline": (
                "Tell us about your roofing project "
                "and request a personalized quote."
            ),
            "cta_text": "Request a Quote"
        },

        "services": [
            {"name": service}
            for service in services
        ],

        "service_areas": service_areas,

        "seo": {
            "title": f"{c['name']} | Roofing Services",
            "description": (
                f"Explore roofing services from {c['name']}."
            )
        }
    }

def register_landing_pages(app, d, current):
    lead_quality.register(app,d,current)
    showcase.register(app,d,current)
    contact_check.register(app,d)
    register_delivery(app, d, current)

    @app.before_request
    def protect_landing_pages():

        if not request.path.startswith(
            ("/api/landing-pages", "/admin/landing-pages")
        ):
            return

        session = current()

        if not session:
            if request.path.startswith("/admin/"):
                return redirect("/login")

            return jsonify(error="Unauthorized"), 401

        if request.method not in ("GET", "HEAD", "OPTIONS"):

            token = request.headers.get("X-CSRF-Token", "")

            if not hmac.compare_digest(token, session["csrf"]):
                return jsonify(error="Forbidden"), 403


    @app.post("/api/landing-pages/generate")
    def generate_landing_page():

        db = d()
        body = request.get_json(silent=True)

        if not isinstance(body, dict):
            return jsonify(error="Invalid request"), 400

        contractor_id = body.get("contractor_id")

        if not isinstance(contractor_id, str):
            return jsonify(error="Contractor ID required"), 400

        contractor = db.run(
            "SELECT * FROM contractors WHERE id=?",
            (contractor_id,)
        ).fetchone()

        if not contractor:
            return jsonify(error="Contractor not found"), 404

        import budget
        if budget.blocked(db,contractor_id):
            return jsonify(error="Verify the monthly Stripe budget first."),409
        mode, tone = body.get("mode","template"), body.get("tone","friendly")
        if mode=="hosted_ai" and not ai_copy.hosted_enabled():
            return jsonify(error="Hosted AI is disabled."),403
        if mode not in ("local_ai","template","hosted_ai") or tone not in ("friendly","direct","reassuring"):
            return jsonify(error="Choose a valid generation mode and voice."),400
        # Release the read transaction while the local model is running.
        db.commit()
        content = generate_content(contractor)
        metadata = ai_copy.generate(content, mode, tone)
        try:
            content["showcase"]=showcase.settings(db,contractor_id,body)
            db.commit()
        except ValueError:
            return jsonify(error="Check the layout, project photos and captions. Portfolio requires a photo."),400
        now = utc_now()

        try:
            if not db.pg:
                db.run("BEGIN IMMEDIATE")
            latest = db.run("SELECT * FROM contractors WHERE id=?"+(" FOR SHARE" if db.pg else ""),
                            (contractor_id,)).fetchone()
            if not latest or dict(latest)!=dict(contractor):
                db.c.rollback()
                return jsonify(error="Contractor changed. Please generate again."),409
            db.run("""
                INSERT INTO landing_pages
                (id, contractor_id, template_key, status,
                 created_at, updated_at)
                VALUES (?, ?, 'roofing', 'draft', ?, ?)
                ON CONFLICT(contractor_id) DO NOTHING
            """, (
                uuid.uuid4().hex,
                contractor_id,
                now,
                now
            ))

            # Lock the parent record before allocating a version.
            db.run("""
                UPDATE landing_pages
                SET updated_at=?
                WHERE contractor_id=?
            """, (now, contractor_id))

            page = db.run("""
                SELECT * FROM landing_pages
                WHERE contractor_id=?
            """, (contractor_id,)).fetchone()

            page_id = page["id"]

            next_version = db.run("""
                SELECT COALESCE(MAX(version), 0) + 1 AS n
                FROM landing_page_versions
                WHERE landing_page_id=?
            """, (page_id,)).fetchone()["n"]

            version_id = uuid.uuid4().hex

            db.run("""
                INSERT INTO landing_page_versions
                (id, landing_page_id, version,
                 content_json, schema_version,
                 generation_method, is_published,
                 created_at)
                VALUES (?, ?, ?, ?, 2, ?, 0, ?)
            """, (
                version_id,
                page_id,
                next_version,
                json.dumps(content),
                metadata["method"],
                now
            ))

            db.commit()

        except Exception:
            db.c.rollback()
            raise

        return jsonify(
            page_id=page_id,
            version_id=version_id,
            generation=metadata,
            version=next_version,
            preview_url=(
                f"/admin/landing-pages/{page_id}/preview"
                f"?version={next_version}"
            ),
            public_url=f"/roofing/{contractor['slug']}"
        ), 201


    @app.get("/api/landing-pages")
    def list_landing_pages():

        rows = d().run("""
            SELECT
                p.id,
                p.status,
                p.updated_at,
                (SELECT v.generation_method FROM landing_page_versions v
                 WHERE v.landing_page_id=p.id ORDER BY v.version DESC LIMIT 1) AS method,
                c.name,
                c.slug,
                c.status AS contractor_status,
                (
                    SELECT MAX(v.version)
                    FROM landing_page_versions v
                    WHERE v.landing_page_id=p.id
                ) AS latest_version,
                (
                    SELECT v.version
                    FROM landing_page_versions v
                    WHERE v.landing_page_id=p.id
                    AND v.is_published=1
                ) AS published_version
            FROM landing_pages p
            JOIN contractors c ON c.id=p.contractor_id
            ORDER BY c.name
        """).fetchall()

        return jsonify([dict(row) for row in rows])


    @app.get("/admin/landing-pages/<page_id>/preview")
    def preview_landing_page(page_id):

        version = request.args.get("version", type=int)

        sql = """
            SELECT v.content_json
            FROM landing_page_versions v
            WHERE v.landing_page_id=?
        """

        args = [page_id]

        if version is not None:
            sql += " AND v.version=?"
            args.append(version)

        sql += " ORDER BY v.version DESC LIMIT 1"

        row = d().run(sql, tuple(args)).fetchone()

        if not row:
            abort(404)

        return render_template(
            "landing/roofing.html",
            **json.loads(row["content_json"])
        )


    @app.post("/api/landing-pages/<page_id>/publish")
    def publish_landing_page(page_id):

        db = d()
        body = request.get_json(silent=True)

        if not isinstance(body, dict):
            return jsonify(error="Invalid request"), 400

        version = body.get("version")

        if type(version) is not int or version < 1:
            return jsonify(error="Invalid version"), 400

        try:

            # Serialize publication changes for this page.
            db.run("""
                UPDATE landing_pages
                SET updated_at=?
                WHERE id=?
            """, (utc_now(), page_id))

            row = db.run("""
                SELECT v.id, c.id AS cid, c.status AS contractor_status
                FROM landing_page_versions v
                JOIN landing_pages p
                    ON p.id=v.landing_page_id
                JOIN contractors c
                    ON c.id=p.contractor_id
                WHERE p.id=? AND v.version=?
            """, (page_id, version)).fetchone()

            if not row:
                db.c.rollback()
                return jsonify(error="Version not found"), 404

            import budget
            if budget.blocked(db,row["cid"]):
                db.c.rollback()
                return jsonify(error="Verify the monthly Stripe budget first."),409
            if row["contractor_status"] != "active":
                db.c.rollback()
                return jsonify(
                    error="Contractor must be active"
                ), 409

            db.run("""
                UPDATE landing_page_versions
                SET is_published=0
                WHERE landing_page_id=?
            """, (page_id,))

            db.run("""
                UPDATE landing_page_versions
                SET is_published=1
                WHERE id=?
            """, (row["id"],))

            db.run("""
                UPDATE landing_pages
                SET status='published', updated_at=?
                WHERE id=?
            """, (utc_now(), page_id))

            db.commit()

        except Exception:
            db.c.rollback()
            raise

        return jsonify(ok=True, published_version=version)


    @app.post("/api/landing-pages/<page_id>/unpublish")
    def unpublish_landing_page(page_id):

        db = d()

        try:

            result = db.run("""
                UPDATE landing_pages
                SET status='draft', updated_at=?
                WHERE id=?
            """, (utc_now(), page_id))

            if result.rowcount == 0:
                db.c.rollback()
                return jsonify(error="Page not found"), 404

            db.run("""
                UPDATE landing_page_versions
                SET is_published=0
                WHERE landing_page_id=?
            """, (page_id,))

            db.commit()

        except Exception:
            db.c.rollback()
            raise

        return jsonify(ok=True)


    @app.get("/roofing/<slug>")
    def public_landing_page(slug):
        import local_search
        import organic

        row = d().run("""
            SELECT c.id AS cid, c.service_areas, v.content_json, v.id AS live_id
            FROM contractors c
            JOIN landing_pages p
                ON p.contractor_id=c.id
            JOIN landing_page_versions v
                ON v.landing_page_id=p.id
            WHERE c.slug=?
                AND c.status='active'
                AND p.status='published'
                AND v.is_published=1
        """, (slug,)).fetchone()

        if not row:
            abort(404)

        page = json.loads(row["content_json"])
        area = request.args.get("zip", "")
        service = request.args.get("service", "")
        return render_template(
            "landing/roofing.html",
            local_cities={k:v[0] for k,v in local_search.CITIES.items() if set(v[1]).intersection(page["service_areas"], {s.strip() for s in row["service_areas"].split(",")})},
            search_zip=area if area in page["service_areas"] else "",
            search_service=service if service in {s["name"] for s in page["services"]} else "",
            experiment=growth.experiment_enabled(row["cid"]), tracking_phone=provider_metrics.phone(row['cid']), slots=appointments.available(d(),row["cid"]), public_origin=organic.origin(), public_slug=slug,
            live_version=row["live_id"], booking_url=growth.booking(row["cid"]),
            consent_text=consent_text(json.loads(row["content_json"])["company"]["name"]),
            **page
        )

    # Qualification reserves budget, but never initiates payment or delivery.
    statuses = ("New", "Validated", "Qualified", "Contacted", "Converted",
                "Closed", "Duplicate", "Rejected", "Unqualified", "Lost")

    @app.get("/api/leads/verification")
    def check_setup():
        if not current():
            return jsonify(error="Unauthorized"),401
        return jsonify(enabled=bool(contact_check.enabled(d())))

    @app.get("/api/leads/statuses")
    def lead_statuses():
        if not current():
            return jsonify(error="Unauthorized"), 401
        return jsonify((*statuses,"Budget hold"))

    @app.patch("/api/leads/<lead_id>")
    def update_lead(lead_id):
        session = current()
        if not session:
            return jsonify(error="Unauthorized"), 401
        token = request.headers.get("X-CSRF-Token","")
        if not token.isascii() or not hmac.compare_digest(token,session["csrf"]):
            return jsonify(error="Forbidden"), 403
        body = request.get_json(silent=True)
        if (not isinstance(body,dict) or set(body) != {"status","previous"}
                or body["status"] not in statuses or not isinstance(body["previous"],str)
                or chr(0) in body["previous"]):
            return jsonify(error="Invalid status change."), 400
        db = d()
        changed = db.run("UPDATE leads SET status=? WHERE id=? AND status=?",
                         (body["status"],lead_id,body["previous"]))
        if not changed.rowcount:
            if not db.run("SELECT id FROM leads WHERE id=?", (lead_id,)).fetchone():
                return jsonify(error="Lead not found."), 404
            return jsonify(error="Status changed elsewhere. Refresh Leads before saving."), 409
        reason=""
        status=body["status"]
        if status=="Qualified":
            if contact_check.pending(db,lead_id):
                db.c.rollback()
                return jsonify(error="Confirm mobile number before qualifying this request."),409
            if (contractor_mail.route(db,lead_id) is not None and
                    not contractor_mail.ready(db,lead_id)):
                db.c.rollback()
                return jsonify(error="Check the approved contractor inbox and active Gmail sender before qualifying."),409
            from delivery import reserve
            reason=reserve(db,lead_id,session["email"])
            if reason:
                status="Budget hold"
                db.run("UPDATE leads SET status=? WHERE id=?",(status,lead_id))
            db.run("""UPDATE demo_outbox SET state=?,reason=?,updated_at=?
                      WHERE lead_id=? AND state!='Simulated'""",
                   ("Held" if reason else "Draft",reason,utc_now(),lead_id))
        import time
        event = json.dumps(dict(action="lead_status",lead=lead_id,
                                previous=body["previous"],status=status))
        db.run("INSERT INTO audit VALUES(?,?,?,?)",
               (time.time(),session["email"],event,request.remote_addr))
        import dispatch
        if status=="Qualified":
            dispatch.enqueue(db,lead_id)
        db.commit()
        if status in ("Qualified","Budget hold"):
            dispatch.wake(app,d,force=True)
        return jsonify(status=status,reason=reason)

    @app.get("/api/leads")
    def recent_leads():
        if not current():
            return jsonify(error="Unauthorized"), 401
        offset = request.args.get("offset",0,type=int)
        if not 0 <= offset <= 2147483647:
            return jsonify(error="Invalid page."),400
        rows = d().run("""SELECT l.id, l.contractor_id, l.created_at, l.customer_name, l.service, l.status,
                          r.info AS review_info,r.flags,r.notes,r.reason,CASE WHEN r.photo IS NOT NULL AND r.photo!='' THEN 1 ELSE 0 END AS has_photo,
                          v.mail_ok,v.sms_ok,v.ref AS verification_ref,c.name AS contractor, q.email, q.phone, q.zip, q.message, o.state AS delivery, o.reason AS hold_reason, b.amount_cents AS reserved_cents
                          FROM leads l LEFT JOIN contractors c ON c.id=l.contractor_id
                          LEFT JOIN quote_details q ON q.lead_id=l.id LEFT JOIN quote_review r ON r.fingerprint=q.fingerprint LEFT JOIN contact_checks v ON v.fingerprint=q.fingerprint LEFT JOIN demo_outbox o ON o.lead_id=l.id
                          LEFT JOIN lead_reservations b ON b.lead_id=l.id
                          ORDER BY l.created_at DESC, l.id LIMIT 100 OFFSET ?""",(offset,)).fetchall()
        leads=[]
        for row in rows:
            item=lead_quality.review(row)
            if item["sms_ok"] and item["contractor"] in ("Moran Roofing","A Better Roofing Company"):
                item["contractor_inbox"]=contractor_mail.route(d(),item["id"])
            leads.append(item)
        return jsonify(leads)

    @app.post("/roofing/<slug>")
    def submit_quote(slug):
        request.max_content_length=256000
        import hashlib
        if not allow_quote(d()):
            return jsonify(error="Too many requests. Wait five minutes before retrying."),429
        body = request.get_json(silent=True)
        limits = dict(name=120,email=254,phone=30,zip=5,service=160,message=1000,version=64)
        if not isinstance(body,dict) or body.get("consent") is not True:
            return jsonify(error="Please confirm permission to contact you."), 400
        data = {}
        for key,limit in limits.items():
            value = body.get(key, "")
            if (not isinstance(value,str) or len(value)>limit or chr(0) in value
                    or not value.strip()):
                return jsonify(error="Check the "+key+" field."), 400
            data[key] = value.strip()
        phone = re.sub(r"[ ().+-]", "", data["phone"])
        if not re.fullmatch(r"1?[0-9]{10}",phone):
            return jsonify(error="Enter a US phone number with area code."), 400
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",data["email"]):
            return jsonify(error="Check your email address."), 400
        db = d()
        if not db.pg:
            db.run("BEGIN IMMEDIATE")
        row = db.run("""SELECT c.id, c.service_areas, c.services, v.id AS vid, v.content_json
                       FROM contractors c JOIN landing_pages p ON p.contractor_id=c.id
                       JOIN landing_page_versions v ON v.landing_page_id=p.id
                       WHERE c.slug=? AND c.status='active' AND p.status='published'
                       AND v.is_published=1""" + (" FOR SHARE" if db.pg else ""), (slug,)).fetchone()
        if not row or row["vid"] != data["version"]:
            return jsonify(error="This page has changed. Refresh before submitting."), 409
        content = json.loads(row["content_json"])
        if (not re.fullmatch("[0-9]{5}",data["zip"]) or data["zip"] not in content["service_areas"]
                or data["zip"] not in [x.strip() for x in row["service_areas"].split(",")]):
            return jsonify(error="This ZIP code is outside our service area."), 400
        if (data["service"] not in [x["name"] for x in content["services"]]
                or data["service"] not in [x.strip() for x in row["services"].split(",")]):
            return jsonify(error="Please select an available service."), 400
        try:
            intake=lead_quality.parse(body)
        except ValueError as e:
            return jsonify(error=str(e)),400
        now = utc_now()
        lead_id = str(uuid.uuid4())
        fingerprint = hashlib.sha256(json.dumps([row["id"],now[:10],phone[-10:],data["zip"],
            data["service"],data["email"].lower(),data["message"],data["name"]]).encode()).hexdigest()
        db.run("""INSERT INTO leads(id,contractor_id,customer_name,city,service,created_at)
                  VALUES(?,?,?,'',?,?)""",(lead_id,row["id"],data["name"],data["service"],now))
        saved = db.run("""INSERT INTO quote_details
                        (lead_id,version_id,email,phone,zip,message,fingerprint)
                        VALUES(?,?,?,?,?,?,?) ON CONFLICT(fingerprint) DO NOTHING""",
                       (lead_id,row["vid"],data["email"],data["phone"],data["zip"],data["message"],fingerprint))
        if not saved.rowcount:
            db.c.rollback()
            return jsonify(ok=True)
        db.run("INSERT INTO quote_permissions(lead_id,captured_at,wording) VALUES(?,?,?)",
               (lead_id,now,consent_text(content["company"]["name"],body.get("email_share")=="v1")))
        if not body.get("slot") and appointments.available(db,row["id"]):
            db.c.rollback()
            return jsonify(error="Choose an appointment time or Arrange later."),400
        if body.get("slot") and body["slot"]!="later" and not appointments.reserve(db,row["id"],lead_id,body["slot"]):
            db.c.rollback()
            return jsonify(error="This time is unavailable. Choose another time or select Arrange later."),409
        import organic
        lead_quality.record(db,fingerprint,intake,data,data["zip"])
        ref=contact_check.begin(db,fingerprint)
        organic.record_quote(db,lead_id,data)
        prepare(db, lead_id, row["id"], now)
        growth.count(db,row["id"],"quote",row["vid"])
        db.commit()
        return jsonify(ok=True,verification=ref), 201
