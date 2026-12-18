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
import growth
from marketplace_launch import HOST


def origin():
    return growth.public_origin() or ("https://"+HOST if os.getenv("RENDER_EXTERNAL_HOSTNAME")==HOST else "")


# Stable editorial topics, independent of contractor identity or location.
GUIDES = {
    "roof-repair": ("Roof Repair", "What to include in a roof repair request",
        "Describe where the problem first appeared, when you noticed it and whether it returns after rain. Include photos you already have and any previous repair dates.",
        "Ask for separate prices for diagnosing the source, fixing the affected area and replacing any damaged material. Check whether interior repairs are included."),
    "roof-replacement": ("Roof Replacement", "How to compare roof replacement estimates",
        "Start with the age of the roof, the current material and any past leaks. Mention solar panels, skylights or an attached garage so each estimate covers the same work.",
        "Compare tear-off, disposal, underlayment, ventilation and flashing. Ask how the price changes if the crew finds damaged decking and who handles permits."),
    "commercial-roofing": ("Commercial Roofing", "Planning work on an occupied building",
        "Give the approximate roof area, building use and access hours. Share maintenance records and any warranty documents available to the property manager.",
        "Ask each bidder to describe staging, tenant disruption, drainage work and how they document the finished roof. Compare service response times separately from installation costs."),
    "gutters": ("Gutters & Downspouts", "Requesting a gutter and drainage estimate",
        "Note which side of the home overflows, where downspouts discharge and whether the issue happens only during heavy rain. Mention existing guards or disconnected sections.",
        "Ask for an itemized comparison of cleaning, resealing, realignment and replacement. Confirm whether outlets, downspouts and debris removal are included."),
    "inspection": ("Roof Inspection & Maintenance", "What should a roof inspection include?",
        "Tell the inspector whether you need a maintenance plan, an assessment after weather damage or a report for a property purchase. Include known leaks and roof age.",
        "Ask for dated photos and a written list of findings grouped by urgency. Confirm whether the fee includes a return visit or an estimate for recommended work."),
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
                               campaign=row["id"],utm_medium=row["medium"]))
        offers.append(dict(service=row["service"],area=row["area"],link="/find-roofers?"+query+"#results"))
    return offers


def manifest(db):
    pages = catalog(db)
    urls = {"/":[list(pages),featured(db)],"/guides/":list(pages)}
    for slug,page in pages.items():
        urls["/guides/"+slug] = [page["title"],page["intro"],page["compare"],page["areas"],
            [c["vid"] for c in page["rows"]],page["offers"]]
    for c in acquisition.inventory(db):
        urls["/roofing/"+c["slug"]] = c["vid"]
    return {path:hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
            for path,value in urls.items()}


def send(key, paths):
    payload = dict(host=HOST,key=key,urlList=["https://"+HOST+p for p in paths])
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


def register(app,d):
    with app.app_context():
        db = d()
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
        return render_template("guides.html",pages=pages,page=pages.get(slug),
                               canonical=origin()+request.path)

    @app.get("/roofing-feed.xml")
    def feed():
        base = origin()
        if not base:
            abort(404)
        root = ET.Element("rss",version="2.0")
        channel = ET.SubElement(root,"channel")
        ET.SubElement(channel,"title").text = "Khadija roofing guides"
        ET.SubElement(channel,"link").text = base+"/guides/"
        ET.SubElement(channel,"description").text = "Roofing estimates and local coverage"
        def item(title,link,summary):
            node = ET.SubElement(channel,"item")
            for tag,value in (("title",title),("link",base+link),("guid",base+link),("description",summary)):
                ET.SubElement(node,tag).text = value
        for slug,page in catalog(d()).items():
            item(page["title"],"/guides/"+slug,page["intro"])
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
                request.path in ("/","/guides/","/api/acquisition","/admin","/sitemap.xml","/find-roofers")
                and os.getenv("RENDER_EXTERNAL_HOSTNAME")==HOST and origin()=="https://"+HOST
                and time.monotonic() >= next_check):
            next_check = time.monotonic()+60
            threading.Thread(target=background,daemon=True).start()
        return response

