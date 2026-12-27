"""Private intake evidence and explainable review priorities. Never auto-qualify."""
import base64, hashlib, hmac, io, json, re, time
from flask import abort, jsonify, request, Response
from PIL import Image, ImageOps

OPTIONS={
    "relationship":["Owner","Authorized manager","HOA representative","Tenant","Other"],
    "property_type":["Single-family home","Multi-family home","Commercial","Other"],
    "timeline":["Urgent","Within 30 days","1â€“3 months","Later this year","Researching"],
    "contact_time":["Morning","Afternoon","Evening","Any time"],
    "roof_age":["Under 5 years","5â€“10 years","11â€“20 years","Over 20 years","Unsure"],
    "estimate":["Under $5,000","$5,000â€“$15,000","Over $15,000","Unsure"]
}
LABELS=dict(relationship="Your role",property_type="Property type",timeline="When is work needed?",
            contact_time="Best time to call",roof_age="Roof age",estimate="Estimated budget")
def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS quote_review(
        fingerprint TEXT PRIMARY KEY, info TEXT NOT NULL, photo TEXT NOT NULL,
        email_key TEXT,phone_key TEXT,address_key TEXT,source_key TEXT,created DOUBLE PRECISION,
        flags TEXT,notes TEXT DEFAULT '',reason TEXT DEFAULT '')""")
    for col in ("email_key","phone_key","address_key","source_key"):
        db.run(f"CREATE INDEX IF NOT EXISTS review_{col} ON quote_review({col},created)")

def parse(f):
    if f.get("website_confirm"):
        raise ValueError("Please leave the hidden field empty.")
    info={"address_opt_in":f.get("address_check")=="yes"}
    for k,opts in OPTIONS.items():
        v=f.get(k,"")
        if v not in opts and not (k in ("estimate","roof_age") and v==""):
            raise ValueError("Check "+LABELS[k].lower()+".")
        info[k]=v
    for k,n in (("street",140),("property_city",70)):
        v=f.get(k)
        if not isinstance(v,str) or not 2<=len(v.strip())<=n or not v.isprintable() or not any(c.isalpha() for c in v):
            raise ValueError("Enter the street address and city.")
        info[k]=v.strip()
    encoded=f.get("damage_photo","")
    if encoded=="":
        return info,""
    if not isinstance(encoded,str) or len(encoded)>230000:
        raise ValueError("Choose a smaller photo.")
    try:
        with Image.open(io.BytesIO(base64.b64decode(encoded,validate=True)),formats=["JPEG","PNG","WEBP"]) as im:
            if im.width*im.height>3000000 or min(im.size)<40:
                raise ValueError()
            clean=ImageOps.exif_transpose(im).convert("RGB")
            clean.thumbnail((800,800))
            out=io.BytesIO()
            clean.save(out,"JPEG",quality=72)
            if out.tell()>150000:
                raise ValueError()
            return info,base64.b64encode(out.getvalue()).decode()
    except (ValueError,OSError,SyntaxError,Image.DecompressionBombError) as exc:
        raise ValueError("Choose another roof photo or remove the upload.") from exc

def record(db,key,parsed,data,area):
    import location_review
    info,photo=parsed
    info["location"]=location_review.assess(info,area)
    now=time.time()
    email=data["email"].lower()
    local,domain=email.rsplit("@",1)
    if domain in ("gmail.com","googlemail.com"):
        email=local.split("+")[0].replace(".","")+"@gmail.com"
    def digest(v):
        return hashlib.sha256(v.encode()).hexdigest()
    street=re.sub(r"[^a-z0-9]+"," ",info["street"].lower()).strip()
    street=re.sub(r"\b(street|avenue|road|drive|lane|boulevard|court)\b",lambda m:dict(street="st",avenue="ave",road="rd",drive="dr",lane="ln",boulevard="blvd",court="ct")[m[0]],street)
    keys=[digest(email),digest(re.sub("[^0-9]","",data["phone"])[-10:]),digest(area+street),
          digest(str(int(now//86400))+":"+str(request.remote_addr))]
    flags=[]
    location=info["location"]
    if location["city"].startswith("Check city"): flags.append("Review city and ZIP")
    if "review manually" in location["address"]: flags.append("Review street range")
    for col,value,label in zip(("email_key","phone_key","address_key"),keys,("email","phone","address")):
        if db.run(f"SELECT 1 FROM quote_review WHERE {col}=? AND created>=? LIMIT 1",(value,now-30*86400)).fetchone():
            flags.append("Repeat "+label+" within 30 days")
    if db.run("SELECT COUNT(*) AS n FROM quote_review WHERE source_key=? AND created>?",(keys[3],now-900)).fetchone()["n"]>=3:
        flags.append("Multiple requests from one network")
    if any(domain==x or domain.endswith("."+x) for x in ("mailinator.com","yopmail.com","guerrillamail.com","10minutemail.com","tempmail.com","sharklasers.com")):
        flags.append("Possible disposable email")
    msg=data["message"].lower()
    if re.search(r"https?://|www\.|(.)\1{6}|\b(?:asdf|qwerty|lorem ipsum|buy now)\b",msg) or len(set(re.findall(r"[a-z]+",msg)))<2:
        flags.append("Check project description")
    if not any(c.isdigit() for c in street):
        flags.append("Check street number")
    db.run("""INSERT INTO quote_review(fingerprint,info,photo,email_key,phone_key,address_key,source_key,created,flags)
              VALUES(?,?,?,?,?,?,?,?,?)""",(key,json.dumps(info),photo,*keys,now,json.dumps(flags)))

def review(row):
    d=dict(row)
    info=d.pop("review_info")
    fields={k:d.pop(k) for k in ("flags","notes","reason","has_photo")}
    if not info:
        d["quality"]=None
        return d
    info=json.loads(info)
    flags=json.loads(fields.pop("flags"))
    words=set(re.findall(r"\w+",d["message"].lower()))
    points={
        "Mobile confirmed":20 if d["sms_ok"] else 0,
        "Covered ZIP and address supplied":10 if any(f in flags for f in ("Check street number","Review city and ZIP","Review street range")) else 20,
        "Owner or representative declared":15 if info["relationship"] in OPTIONS["relationship"][:3] else 0,
        "Detailed project":0 if "Check project description" in flags else 15 if len(words)>=8 else 5,
        "Timeline":10 if info["timeline"]!="Researching" else 0,
        "Phone format only":5,
        "Photo supplied":5 if fields["has_photo"] else 0,
        "No repeat or abuse signals":0 if any(not f.startswith("Review ") for f in flags) else 10}
    score=sum(points.values())
    band="High priority" if score>=85 else "Review" if score>=65 else "Needs clarification" if score>=40 else "Low information"
    d["quality"]=dict(score=score,band=band,points=points,flags=flags,info=info,**fields)
    return d

def register(app,d,current):
    @app.get("/api/leads/location-status")
    def location_status():
        if not current(): abort(401)
        import location_review
        return jsonify(ready=location_review.health=="IPv4 and IPv6 lookups passed", detail=location_review.health)

    app.jinja_env.globals.update(quality_options=OPTIONS,quality_labels=LABELS)
    @app.get("/api/leads/<lid>/roof-photo")
    def roof_photo(lid):
        if not current(): abort(401)
        row=d().run("SELECT photo FROM quote_review r JOIN quote_details q ON q.fingerprint=r.fingerprint WHERE q.lead_id=?",(lid,)).fetchone()
        if not row or not row["photo"]: abort(404)
        return Response(base64.b64decode(row["photo"]),mimetype="image/jpeg",headers={"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"})
    @app.post("/api/leads/<lid>/review")
    def save_review(lid):
        staff=current()
        if not staff: abort(401)
        if not hmac.compare_digest(request.headers.get("X-CSRF-Token","").encode(),staff["csrf"].encode()): abort(403)
        body=request.get_json(silent=True)
        if not isinstance(body,dict) or any(not isinstance(body.get(k),str) or len(body[k])>n or chr(0) in body[k] for k,n in (("notes",500),("reason",120))):
            return jsonify(error="Check review notes."),400
        db=d()
        if not db.run("UPDATE quote_review SET notes=?,reason=? WHERE fingerprint=(SELECT fingerprint FROM quote_details WHERE lead_id=?)",(body["notes"].strip(),body["reason"].strip(),lid)).rowcount: abort(404)
        db.commit()
        return jsonify(ok=True)
