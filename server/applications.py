"""Private applications. A mailbox challenge and website response never grant access."""
import hashlib,hmac,http.client,ipaddress,json,re,secrets,socket,ssl,time
from urllib.parse import urlsplit
from flask import request,render_template,jsonify,abort
import gmail_sender

def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS roofer_applications(
      id TEXT PRIMARY KEY, details TEXT NOT NULL,email TEXT NOT NULL, network_key TEXT NOT NULL,
      code TEXT NOT NULL, created DOUBLE PRECISION NOT NULL, attempts INTEGER DEFAULT 0,
      stage TEXT NOT NULL, site TEXT DEFAULT '', cid TEXT, reviewer TEXT DEFAULT '')""")
    db.run("CREATE INDEX IF NOT EXISTS application_time ON roofer_applications(created)")
    db.commit()

def clean_host(value):
    url=urlsplit(value)
    host=url.hostname or ""
    if (url.scheme!="https" or url.netloc.lower()!=host or url.path not in ("","/") or url.query or url.fragment
        or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",host)):
        raise ValueError("Enter the company homepage, such as https://example.com")
    return host

def check_site(host,diagnostic=False):
    # Pin the verified public IP at connect time. No redirects, cookies or response body.
    try:
        ips=[ipaddress.ip_address(r[4][0]) for r in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)]
        if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
            return "Non-public DNS" if diagnostic else "Unavailable"
        ip=next((x for x in ips if x.version==4),ips[0])
        with socket.create_connection((str(ip),443),timeout=3) as sock:
            with ssl.create_default_context().wrap_socket(sock,server_hostname=host) as secure:
                # A synchronous worker cannot serve its own recursive GET.
                if host in ("onecallonepro.com","www.onecallonepro.com","khadija-admin.onrender.com"):
                    return "TLS certificate verified - marketplace domain, review affiliation"
                secure.sendall(("GET / HTTP/1.1\r\nHost: "+host+"\r\nUser-Agent: OneCallOnePro/1.0\r\nConnection: close\r\n\r\n").encode("ascii"))
                with http.client.HTTPResponse(secure) as response:
                    response.begin()
                    if 200<=response.status<300: return "HTTPS reachable"
                    if 300<=response.status<400: return "Redirect · review destination"
                    return "HTTP "+str(response.status)+" · review manually"
    except Exception as exc: return type(exc).__name__ if diagnostic else "Unavailable"

def details(f):
    data={}
    for field,limit in (("name",100),("contact_email",150),("website_url",240),("license",32),
                        ("contact_phone",25),("services",280),("service_areas",280),("representative",80)):
        value=f.get(field,"").strip()
        if not 2<=len(value)<=limit or not value.isprintable(): raise ValueError("Check all required fields.")
        data[field]=value
    host=clean_host(data["website_url"])
    data["website_url"]="https://"+host
    email=data["contact_email"].lower()
    if not re.fullmatch(r"[a-z0-9_+.-]+@[a-z0-9.-]+\.[a-z]{2,63}",email): raise ValueError("Enter a valid business email.")
    data["contact_email"]=email
    if not re.fullmatch(r"1?[0-9]{10}",re.sub(r"[ +().-]","",data["contact_phone"])): raise ValueError("Check the US phone number.")
    if not re.fullmatch(r"[0-9]{5}(?:,\s*[0-9]{5})*",data["service_areas"]): raise ValueError("Separate five-digit ZIP codes with commas.")
    if not re.fullmatch(r"[0-9]{4,10}",data["license"]): raise ValueError("Enter your numeric California contractor license.")
    if f.get("agree")!="yes" or f.get("fax"): raise ValueError("Confirm your authority to apply.")
    return data

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def register(app,d,current):
    def page(mode="apply",error="",ref="",status=200):
        return render_template("join.html",mode=mode,error=error,ref=ref),status

    @app.route("/join",methods=["GET","POST"])
    def apply_roofer():
        if request.method=="GET": return page()
        if request.headers.get("Sec-Fetch-Site")=="cross-site": abort(403)
        try: data=details(request.form)
        except ValueError as e: return page(error=str(e),status=400)
        db=d()
        if db.pg: db.run("SELECT pg_advisory_xact_lock(78139043)")
        else: db.run("BEGIN IMMEDIATE")
        now=time.time()
        db.run("DELETE FROM roofer_applications WHERE stage IN ('pending','failed') AND created<?",(now-86400,))
        key=digest(str(int(now//86400))+":"+str(request.remote_addr))
        email=data["contact_email"]
        counts=db.run("""SELECT COUNT(*) AS total,
          COUNT(CASE WHEN network_key=? AND created>? THEN 1 END) AS network,
          COUNT(CASE WHEN email=? AND created>? THEN 1 END) AS inbox
          FROM roofer_applications WHERE created>?""",(key,now-3600,email,now-3600,now-86400)).fetchone()
        if counts["network"]>=5 or counts["inbox"]>=3 or counts["total"]>=25:
            return page(error="Application limit reached. Try again later.",status=429)
        sender=gmail_sender.connection(db)
        if not sender or sender["mode"]!="active" or sender["owner"]!="onecallonepro@gmail.com":
            return page(error="Email verification unavailable. Please try again later.",status=503)
        ref=secrets.token_hex(16)
        code=f"{secrets.randbelow(100000000):08d}"
        db.run("""INSERT INTO roofer_applications(id,details,email,network_key,code,created,stage)
                   VALUES(?,?,?,?,?,?,'pending')""",(ref,json.dumps(data),email,key,digest(ref+code),now))
        db.commit()
        try:
            if not gmail_sender.send(gmail_sender.unseal(sender),email,dict(subject="Confirm your OneCallOnePro contractor application",
                body="Enter "+code+" in the application form within 15 minutes. Do not share this code. If you did not apply, ignore this message.")):
                raise ValueError()
        except gmail_sender.ERRORS:
            db.run("UPDATE roofer_applications SET stage='failed',code='' WHERE id=?",(ref,))
            db.commit()
            return page(error="Delivery could not be confirmed. Please try again later.",status=503)
        return page("verify",ref=ref)

    @app.post("/join/confirm")
    def confirm_application():
        ref=request.form.get("ref","")
        if not re.fullmatch("[0-9a-f]{32}",ref): abort(400)
        db=d()
        row=db.run("""UPDATE roofer_applications SET attempts=attempts+1
          WHERE id=? AND stage='pending' AND attempts<5 AND created>? RETURNING code,details""",(ref,time.time()-900)).fetchone()
        if not row: return page(error="Code expired or already used. Start a new application if needed.",status=400)
        if not hmac.compare_digest(row["code"],digest(ref+request.form.get("code","").strip())):
            db.commit()
            return page("verify","Incorrect code. Check your inbox.",ref,400)
        db.run("UPDATE roofer_applications SET stage='review',code='',network_key='' WHERE id=?",(ref,))
        db.commit()
        status=check_site(clean_host(json.loads(row["details"])["website_url"]))
        db.run("UPDATE roofer_applications SET site=? WHERE id=?",(status,ref))
        db.commit()
        return page("done")

    @app.get("/api/contractors/location-status")
    def location_status():
        import location_review
        return jsonify(ready=location_review.health=="IPv4 and IPv6 lookups passed", detail=location_review.health)

    @app.get("/api/contractors/website-check")
    def website_status():
        return jsonify(result=check_site("onecallonepro.com",diagnostic=True))

    @app.get("/api/contractors/applications")
    def applications():
        rows=d().run("""SELECT id,details,stage,site,created FROM roofer_applications
            WHERE stage IN ('review','approved') ORDER BY created DESC""")
        result=[]
        for r in rows:
            data=json.loads(r["details"])
            host=clean_host(data["website_url"]).removeprefix("www.")
            result.append(dict(id=r["id"],details=data,stage=r["stage"],site=r["site"],
              aligned=data["contact_email"].split("@")[-1]==host))
        return jsonify(result)

    @app.post("/api/contractors/applications/<ref>")
    def decide(ref):
        db=d()
        body=request.get_json(silent=True)
        action=body.get("action") if isinstance(body,dict) else None
        if action not in ("approved","declined"): abort(400)
        changed=db.run("""UPDATE roofer_applications SET stage=?,reviewer=? WHERE id=? AND
           (stage='review' OR (stage='approved' AND ?='declined'))""",(action,current()["email"],ref,action))
        db.commit()
        if not changed.rowcount: return jsonify(error="Refresh applications."),409
        return jsonify(ok=True)

def complete(db,ref,data,cid):
    row=db.run("SELECT details FROM roofer_applications WHERE id=? AND stage='approved'",(ref,)).fetchone()
    if not row: return False
    original=json.loads(row["details"])
    if any(data[k]!=original[k] for k in ("contact_email","license","website_url")) or data["notification_emails"]!=original["contact_email"]:
        return False
    return db.run("UPDATE roofer_applications SET stage='onboarded',cid=? WHERE id=? AND stage='approved'",(cid,ref)).rowcount==1
