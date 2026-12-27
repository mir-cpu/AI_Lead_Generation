"""First-party aggregate events, contractor booking links and Jobber exports."""
import csv
import io
import json
import os
from datetime import datetime, timezone
from urllib.parse import urlsplit
from flask import request, jsonify, Response, abort


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS daily_priority(
        contractor_id TEXT PRIMARY KEY REFERENCES contractors(id) ON DELETE CASCADE,
        day TEXT NOT NULL, priority TEXT NOT NULL)""")
    db.run("""CREATE TABLE IF NOT EXISTS growth_counts(
        contractor_id TEXT NOT NULL REFERENCES contractors(id) ON DELETE CASCADE,
        month TEXT NOT NULL, source TEXT NOT NULL, event TEXT NOT NULL,
        n INTEGER NOT NULL, PRIMARY KEY(contractor_id,month,source,event))""")


def experiment_enabled(cid):
    return cid in os.getenv("KHADIJA_CTA_TEST_IDS","").split(",")


def booking(cid):
    try:
        value = json.loads(os.getenv("KHADIJA_BOOKING_LINKS","{}")).get(cid)
        if not isinstance(value,str) or len(value)>512 or any(ord(ch)<=32 or ch=="\\" for ch in value):
            return None
        parsed = urlsplit(value)
        if parsed.scheme=="https" and parsed.hostname and not parsed.username and not parsed.password:
            return value
    except (ValueError, AttributeError):
        pass
    return None


def partners(cid):
    import re
    try:
        names=json.loads(os.getenv("KHADIJA_REFERRAL_SITES","{}")).get(cid)
        if isinstance(names,list):
            return sorted({s for s in names[:50] if isinstance(s,str) and re.fullmatch(r"[a-z0-9.-]{3,100}",s)})
    except (ValueError,AttributeError):
        pass
    return []


def count(db, cid, event, version=None):
    medium = request.args.get("utm_medium","").lower()
    source = {"cpc":"Paid search","ppc":"Paid search","organic":"Organic","local":"Local directory",
              "email":"Email","referral":"Referral","social":"Social"}.get(medium,"Other / untagged")
    ref=request.args.get("partner","").lower()
    if medium=="referral" and ref in partners(cid):
        source="Referral / "+ref
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    db.run("""INSERT INTO growth_counts(contractor_id,month,source,event,n)
              VALUES(?,?,?,?,1) ON CONFLICT(contractor_id,month,source,event)
              DO UPDATE SET n=growth_counts.n+1""",(cid,month,source,event))


    variant=request.args.get("variant")
    if version and event in ("view","quote") and variant in ("A","B") and experiment_enabled(cid):
        db.run("""INSERT INTO growth_counts(contractor_id,month,source,event,n)
                  VALUES(?,?,?,?,1) ON CONFLICT(contractor_id,month,source,event)
                  DO UPDATE SET n=growth_counts.n+1""",
                  (cid,month,"CTA "+variant+" / "+version,event))


def summary(db,month):
    metrics = {}
    for row in db.run("SELECT * FROM growth_counts WHERE month=? ORDER BY source",(month,)).fetchall():
        metrics.setdefault(row["contractor_id"],{}).setdefault(row["source"],{})[row["event"]]=row["n"]
    return metrics


def cell(value):
    text = " ".join(str(value).split())
    return "'"+text if text.startswith(("=","+","-","@")) else text


def register(app,d,current):
    @app.get("/api/growth-review")
    def growth_review():
        if not current():
            abort(401)
        from growth_review import review
        return jsonify(review(d()))


    @app.post("/roofing/<slug>/events/<event>")
    def track(slug,event):
        if event not in ("view","phone","booking","start") or request.headers.get("X-Khadija-Event")!="1":
            abort(400)
        db=d()
        row=db.run("""SELECT c.id,v.id AS version FROM contractors c JOIN landing_pages p ON p.contractor_id=c.id
            JOIN landing_page_versions v ON v.landing_page_id=p.id
            WHERE c.slug=? AND c.status='active' AND p.status='published' AND v.is_published=1""",
            (slug,)).fetchone()
        if not row or (event=="booking" and not booking(row["id"])):
            abort(404)
        count(db,row["id"],event,row["version"])
        db.commit()
        return "",204

    @app.get("/api/contractors/<cid>/jobber/<lid>.csv")
    def jobber(cid,lid):
        if not current():
            abort(401)
        row=d().run("""SELECT l.customer_name,l.service,l.id,q.email,q.phone,q.zip,q.message
            FROM leads l JOIN contractors c ON c.id=l.contractor_id
            JOIN quote_details q ON q.lead_id=l.id JOIN quote_permissions a ON a.lead_id=l.id
            JOIN lead_reservations r ON r.lead_id=l.id AND r.contractor_id=c.id
            JOIN demo_outbox o ON o.lead_id=l.id AND o.company=c.name
            WHERE c.id=? AND l.id=? AND c.status='active' AND l.status='Qualified'""",(cid,lid)).fetchone()
        if not row:
            abort(404)
        out=io.StringIO(newline="")
        writer=csv.writer(out,quoting=csv.QUOTE_ALL)
        writer.writerow(["Full name","Email","Phone number","Lead Source","Note"])
        note=f"One Call One Pro {lid} | {row['service']} | ZIP {row['zip']} | {row['message']}"
        writer.writerow([cell(row[key]) for key in ("customer_name","email","phone")]+["One Call One Pro",cell(note)])
        return Response(out.getvalue(),mimetype="text/csv",headers={
            "Content-Disposition":f'attachment; filename="jobber-{cid}-{lid}.csv"'})

def public_origin():
    import re
    origin=os.getenv("KHADIJA_PUBLIC_ORIGIN","").rstrip("/")
    if re.fullmatch(r"https://[a-zA-Z0-9.-]+",origin):
        return origin
    return ""


def search_routes(app,d):
    from xml.etree import ElementTree as ET
    import organic

    @app.get("/sitemap.xml")
    def sitemap():
        origin=organic.origin()
        root=ET.Element("urlset",xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
        if origin:
            rows=d().run("""SELECT DISTINCT c.slug FROM contractors c
                JOIN landing_pages p ON p.contractor_id=c.id
                JOIN landing_page_versions v ON v.landing_page_id=p.id
                WHERE c.status='active' AND p.status='published' AND v.is_published=1
                ORDER BY c.slug""").fetchall()
            ET.SubElement(ET.SubElement(root,"url"),"loc").text=origin+"/"
            import local_search
            for path in list(local_search.paths(local_search.markets(d())))+["/join","/guides/"]+["/guides/"+s for s in organic.catalog(d())]:
                ET.SubElement(ET.SubElement(root,"url"),"loc").text=origin+path
            for row in rows:
                ET.SubElement(ET.SubElement(root,"url"),"loc").text=origin+"/roofing/"+row["slug"]
        return Response(ET.tostring(root,encoding="utf-8",xml_declaration=True),mimetype="application/xml")

    @app.get("/robots.txt")
    def robots():
        origin=organic.origin()
        body="User-agent: *\nDisallow: /\n"
        if origin:
            body+="Allow: /join$\nAllow: /privacy$\nAllow: /terms$\nAllow: /static/\n"
            body+="Allow: /$\nAllow: /areas/\nAllow: /guides/\nAllow: /roofing-feed.xml\nAllow: /find-roofers\nAllow: /*.txt$\nAllow: /roofing/\nAllow: /sitemap.xml\nSitemap: "+origin+"/sitemap.xml\n"
        return Response(body,mimetype="text/plain")
