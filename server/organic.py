"""Free search distribution. Only already-public listings and reviewed campaign links."""
import hashlib
import json
import os
import threading
import time
import uuid
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from xml.etree import ElementTree as ET

from flask import abort, render_template, request, Response
import acquisition
import guide_content
import local_search
import growth
from marketplace_launch import HOST


# Keep provider callbacks and admin sessions on their registered host.
PUBLIC_HOST = "onecallonepro.com"

def origin():
    if os.getenv("RENDER_EXTERNAL_HOSTNAME")==HOST:
        return "https://"+PUBLIC_HOST
    return growth.public_origin()


# Stable editorial topics, independent of contractor identity or location.
GUIDES = {
    "roof-repair": ("Roof Repair", "What to include in a roof repair request",
        "Describe where the problem first appeared, when you noticed it and whether it returns after rain. Include photos you already have and any previous repair dates.",
        "Ask for separate prices for diagnosing the source, fixing the affected area and replacing any damaged material. Check whether interior repairs are included."),
    "roof-replacement": ("Roof Replacement", "How to compare roof replacement estimates",
        "Start with the age of the roof, the current material and any past leaks. Mention solar panels, skylights or an attached garage so each estimate covers the same work.",
        "Compare tear-off, disposal, underlayment, ventilation and flashing. Ask how the price changes if the crew finds damaged decking and who handles permits."),
    "commercial-roofing": ("Commercial Roofing", "Commercial roofing on an occupied building",
        "Give the approximate roof area, building use and access hours. Share maintenance records and any warranty documents available to the property manager.",
        "Ask each bidder to describe staging, tenant disruption, drainage work and how they document the finished roof. Compare service response times separately from installation costs."),
    "gutters": ("Gutters & Downspouts", "Requesting a gutter and drainage estimate",
        "Note which side of the home overflows, where downspouts discharge and whether the issue happens only during heavy rain. Mention existing guards or disconnected sections.",
        "Ask for an itemized comparison of cleaning, resealing, realignment and replacement. Confirm whether outlets, downspouts and debris removal are included."),
    "inspection": ("Roof Inspection & Maintenance", "What should a roof inspection include?",
        "Tell the inspector whether you need a maintenance plan, an assessment after weather damage or a report for a property purchase. Include known leaks and roof age.",
        "Ask for dated photos and a written list of findings grouped by urgency. Confirm whether the fee includes a return visit or an estimate for recommended work."),
    "attic-insulation": ("Attic Insulation", "Comparing attic insulation proposals",
        "Share the approximate attic size, rooms with uneven temperatures and any recent roof or ventilation work. Include any existing insulation records.",
        "Ask how the estimate separates preparation, removal, air sealing and new material. Compare the specified material, installed depth and final inspection."),
    "storm-damage": ("Insurance Claims & Storm Damage", "Documenting storm damage for a roofing estimate",
        "List the date of the storm, when you first saw damage and which rooms or exterior surfaces were affected. Gather earlier roof records and any photos you already have.",
        "Request dated photos, an itemized scope and separate estimates for temporary work and permanent repairs. Ask which documents the company provides after the job."),
    "urgent-repairs": ("Emergency Roof Repair & Leak Response", "Emergency roof repair for a leaking roof",
        "Describe the location, when the leak began and whether water is still coming in. Tell the company about access restrictions and previous repairs.",
        "Call the company directly to confirm response time and minimum charges. A marketplace request does not dispatch a crew. Ask what temporary work covers and when permanent repairs can be quoted."),
    "multi-family": ("Multi-Family/HOA", "Multi-family roofing estimates for HOA projects",
        "List the affected buildings, number of units and who coordinates resident access. Include any limits on working hours or use of shared parking.",
        "Request a building-by-building scope, a proposed work sequence and a resident notice schedule. Compare how each estimate handles shared costs and additional work."),
    "re-roofing": ("Re-Roofing", "Planning a re-roofing project",
        "Describe the existing roof covering, any known layers and when the roof was last worked on. Include the approximate building size and your preferred project dates.",
        "Ask whether the proposal involves an overlay or full removal, how the underlying deck will be inspected and what warranty applies to each option."),
}


def catalog(db):
    companies = list(acquisition.inventory(db))
    pages = {}
    for slug,(service,title,intro,compare) in GUIDES.items():
        rows = [c for c in companies if service in c["services"]]
        if rows:
            pages[slug] = dict(service=service,title=title,intro=intro,compare=compare,
                rows=rows,areas=sorted(set.union(*(c["areas"] for c in rows))),offers=[])
    for offer in featured(db,companies):
        for page in pages.values():
            if page["service"] == offer["service"]:
                page["offers"].append(offer)
    guide_content.generate(db,pages)
    return pages


def featured(db, companies=None):
    if companies is None:
        companies = list(acquisition.inventory(db))
    offers = []
    seen = set()
    for row in db.run("""SELECT id,area,service,medium FROM campaigns
                         WHERE approved=1 ORDER BY created DESC"""):
        pair = row["area"],row["service"]
        if pair in seen or not any(c["ready"] and row["area"] in c["areas"]
                                   and row["service"] in c["services"] for c in companies):
            continue
        seen.add(pair)
        query = urlencode(dict(zip=row["area"],service=row["service"],
                               campaign=row["id"],utm_medium="organic"))
        offers.append(dict(service=row["service"],area=row["area"],link="/find-roofers?"+query+"#results"))
    return offers


def manifest(db):
    pages = catalog(db)
    urls = {"/":[list(pages),featured(db)],"/guides/":list(pages)}
    urls.update(local_search.paths(local_search.markets(db)))
    # Include editorial changes as well as inventory updates in search notifications.
    for path in list(urls):
        urls[path] = ["bid-comparison-v1" if path in ("/areas/livermore","/areas/pleasanton") else "area-finder-v1" if path.startswith("/areas/") else "marketplace-20261218",urls[path]]
    urls["/"].append([(c["slug"],c["vid"],c["services"]) for c in acquisition.inventory(db)])
    for slug,page in pages.items():
        urls["/guides/"+slug] = ["city-links-v1",page["title"],page["intro"],page["compare"],page["areas"],
            [c["vid"] for c in page["rows"]],page["offers"],page["faq"]["revision"] if page.get("faq",{}).get("live") else None]
        if slug in ("roof-repair","roof-replacement"): urls["/guides/"+slug].append("comparison-20261218")
    for c in acquisition.inventory(db):
        urls["/roofing/"+c["slug"]] = ["city-resources-v1",c["vid"],sorted(c["areas"])]
    return {path:hashlib.sha256(json.dumps([PUBLIC_HOST,value],sort_keys=True).encode()).hexdigest()
            for path,value in urls.items()}


def send(key, paths):
    payload = dict(host=PUBLIC_HOST,key=key,urlList=["https://"+PUBLIC_HOST+p for p in paths])
    req = Request("https://api.indexnow.org/indexnow",data=json.dumps(payload).encode(),
                  headers={"Content-Type":"application/json"})
    with urlopen(req,timeout=6) as response:
        return response.status


def notify(db):
    now = int(time.time())
    claim = db.run("UPDATE search_distribution SET next_run=? WHERE id=1 AND next_run<=?",
                   (now+300,now))
    db.commit()
    if not claim.rowcount:
        return
    row = db.run("SELECT * FROM search_distribution WHERE id=1").fetchone()
    previous = json.loads(row["sent"])
    current = manifest(db)
    changed = sorted(p for p in previous.keys() | current.keys() if previous.get(p)!=current.get(p))[:1000]
    db.commit()
    if not changed:
        return
    try:
        code = send(row["verification"], changed)
    except HTTPError as error:
        code = error.code
    except OSError:
        code = 0
    if code in (200,202):
        for path in changed:
            if path in current:
                previous[path] = current[path]
            else:
                previous.pop(path,None)
    status = {200:"Received",202:"Accepted for verification",0:"Network error"}.get(code,"HTTP "+str(code))
    db.run("UPDATE search_distribution SET sent=?,result=?,checked=?,next_run=? WHERE id=1",
           (json.dumps(previous),status,now,now+(300 if code in (200,202) else 3600)))
    db.commit()


def source(service):
    slug = request.values.get("guide","")
    return slug if slug in GUIDES and GUIDES[slug][0]==service else ""


def record_quote(db,lid,data):
    slug = source(data["service"])
    campaign = acquisition.campaign(db,data["zip"],data["service"])
    if slug or campaign:
        db.run("INSERT INTO quote_sources(lead_id,guide,campaign) VALUES(?,?,?)",
               (lid,slug,campaign))


def report(db):
    counts = {r["guide"]:r["views"] for r in db.run("SELECT guide,views FROM guide_views")}
    totals = {r["guide"]:r for r in db.run("""SELECT q.guide,COUNT(*) AS requests,
        COUNT(q.lead_id) AS assigned,COUNT(r.lead_id) AS qualified
        FROM (SELECT s.guide,s.lead_id FROM quote_sources s
              UNION ALL SELECT g.guide,m.lead_id FROM guide_requests g
              JOIN market_requests m ON m.id=g.request_id) q
        LEFT JOIN lead_reservations r ON r.lead_id=q.lead_id GROUP BY q.guide""")}
    result = []
    for slug in sorted(counts.keys() | totals.keys()):
        if slug in GUIDES:
            row = totals.get(slug)
            result.append(dict(service=GUIDES[slug][0],views=counts.get(slug,0),
                requests=row["requests"] if row else 0,assigned=row["assigned"] if row else 0,
                qualified=row["qualified"] if row else 0))
    return result


def register(app,d):
    local_search.register(app,d)
    with app.app_context():
        db = d()
        guide_content.init(db)
        db.run("""CREATE TABLE IF NOT EXISTS guide_views(
            guide TEXT PRIMARY KEY,views BIGINT NOT NULL)""")
        db.run("""CREATE TABLE IF NOT EXISTS guide_requests(
            request_id TEXT PRIMARY KEY REFERENCES market_requests(id) ON DELETE CASCADE,
            guide TEXT NOT NULL)""")
        db.run("""CREATE TABLE IF NOT EXISTS quote_sources(
            lead_id TEXT PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
            guide TEXT NOT NULL,campaign TEXT REFERENCES campaigns(id))""")
        db.run("""CREATE TABLE IF NOT EXISTS search_distribution(
            id INTEGER PRIMARY KEY, verification TEXT NOT NULL, sent TEXT DEFAULT '{}',
            result TEXT DEFAULT 'Pending', checked BIGINT DEFAULT 0, next_run BIGINT DEFAULT 0)""")
        db.run("INSERT INTO search_distribution(id,verification) VALUES(1,?) ON CONFLICT(id) DO NOTHING",
               (uuid.uuid4().hex,))
        db.commit()
        key = db.run("SELECT verification FROM search_distribution WHERE id=1").fetchone()["verification"]

    @app.get("/"+key+".txt")
    def search_key():
        return Response(key,mimetype="text/plain")

    @app.get("/guides/")
    @app.get("/guides/<slug>")
    def guides(slug=None):
        pages = catalog(d())
        if slug and slug not in pages:
            abort(404)
        if slug and request.method=="GET":
            d().run("""INSERT INTO guide_views(guide,views) VALUES(?,1)
                     ON CONFLICT(guide) DO UPDATE SET views=guide_views.views+1""",(slug,))
            d().commit()
        return render_template("guides.html",slug=slug,pages=pages,page=pages.get(slug),
                               cities=local_search.CITIES,canonical=origin()+request.path)

    @app.get("/roofing-feed.xml")
    def feed():
        base = origin()
        if not base:
            abort(404)
        root = ET.Element("rss",version="2.0")
        channel = ET.SubElement(root,"channel")
        ET.SubElement(channel,"title").text = "One Call One Pro roofing guides"
        ET.SubElement(channel,"link").text = base+"/guides/"
        ET.SubElement(channel,"description").text = "Roofing estimates and local coverage"
        def item(title,link,summary):
            node = ET.SubElement(channel,"item")
            for tag,value in (("title",title),("link",base+link),("guid",base+link),("description",summary)):
                ET.SubElement(node,tag).text = value
        for slug,page in catalog(d()).items():
            faq = page.get("faq",{})
            summary = page["intro"] + (" " + faq["question"] + " " + faq["answer"] if faq.get("live") else "")
            item(page["title"],"/guides/"+slug,summary)
        for offer in featured(d()):
            item(offer["service"]+" in "+offer["area"],offer["link"],
                 "Compare roofing companies or request a match in your ZIP code.")
        return Response(ET.tostring(root,encoding="utf-8",xml_declaration=True),mimetype="application/rss+xml")

    def background():
        try:
            with app.app_context():
                notify(d())
        except Exception:
            app.logger.exception("Search notification failed")

    next_check = 0
    @app.after_request
    def schedule(response):
        nonlocal next_check
        if (request.method=="GET" and response.status_code==200 and
                (request.path.startswith(("/guides/","/areas/")) or request.path in ("/","/api/acquisition","/admin","/sitemap.xml","/find-roofers","/roofing-feed.xml"))
                and os.getenv("RENDER_EXTERNAL_HOSTNAME")==HOST and origin()=="https://"+PUBLIC_HOST
                and time.monotonic() >= next_check):
            next_check = time.monotonic()+60
            threading.Thread(target=background,daemon=True).start()
        return response

