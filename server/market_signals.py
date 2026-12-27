"""Free, traffic-triggered market analysis. Persist aggregates only."""
import base64, hashlib, http.client, json, os, re, secrets, threading, time, uuid
from datetime import datetime, timezone, timedelta
from urllib.parse import quote, urlencode
from flask import jsonify, redirect, request
import gmail_sender as auth

SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
SITE = "https://onecallonepro.com/"
SEARCH_KEY = "google:onecallonepro.com"
TERMS = ("One Call One Pro","OneCallOnePro","roofers in Livermore","roofers in Pleasanton",
         "roofing services Bay Area","roofing services Livermore CA","roofing services Pleasanton CA",
         "roofing services in Livermore","roofing services in Pleasanton","Bay Area roofers")


def tracked_queries(rows):
    # Persist only the selected public search terms, never arbitrary query text.
    indexed={" ".join(r["keys"][0].lower().split()):r for r in rows if r.get("keys")}
    result=[]
    for term in TERMS:
        row=indexed.get(term.lower())
        if not row or not row.get("impressions"):
            result.append(dict(term=term))
            continue
        result.append(dict(term=term,impressions=int(row["impressions"]),clicks=int(row.get("clicks",0)),
                           position=round(row["position"],1) if row.get("position") else None))
    return result
LOCK = threading.Lock()
next_check = 0


def init(db):
    db.run("CREATE TABLE IF NOT EXISTS market_state(k TEXT PRIMARY KEY, v TEXT, expires DOUBLE PRECISION)")
    db.run("CREATE TABLE IF NOT EXISTS market_drafts(id TEXT PRIMARY KEY, reason TEXT, generated DOUBLE PRECISION, dismissed INTEGER DEFAULT 0)")
    db.commit()


def get(db,key):
    row=db.run("SELECT v FROM market_state WHERE k=? AND expires>?",(key,time.time())).fetchone()
    return row["v"] if row else None


def put(db,key,value,ttl):
    db.run("""INSERT INTO market_state VALUES(?,?,?) ON CONFLICT(k)
        DO UPDATE SET v=excluded.v,expires=excluded.expires""",(key,value,time.time()+ttl))


def connect(db,user):
    row=auth.connection(db)
    if not row or not auth.callback():
        return jsonify(error="Google web client unavailable"),409
    client=auth.unseal(row)
    state="search-"+secrets.token_urlsafe(32)
    verifier=secrets.token_urlsafe(48)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    db.run("DELETE FROM market_state WHERE expires<?",(time.time(),))
    put(db,hashlib.sha256(state.encode()).hexdigest(),auth.seal(dict(owner=user["h"],verifier=verifier)),600)
    db.commit()
    return jsonify(url="https://accounts.google.com/o/oauth2/v2/auth?"+urlencode(dict(
        client_id=client["id"],response_type="code",redirect_uri=auth.callback(),state=state,
        access_type="offline",prompt="consent select_account",scope=SCOPE,
        code_challenge=challenge,code_challenge_method="S256")))


def finish(db,user):
    key=hashlib.sha256(request.form["state"].encode()).hexdigest()
    row=db.run("DELETE FROM market_state WHERE k=? AND expires>? RETURNING v AS encrypted",(key,time.time())).fetchone()
    db.commit()
    try:
        if not row or not request.form.get("code"):
            raise ValueError()
        pending=auth.unseal(row)
        if pending["owner"]!=user["h"]:
            raise ValueError()
        c=auth.unseal(auth.connection(db))
        r=auth.exchange(c,code=request.form["code"],redirect_uri=auth.callback(),
                        grant_type="authorization_code",code_verifier=pending["verifier"])
        if set(r["scope"].split())!={SCOPE} or not r.get("refresh_token"):
            raise ValueError()
        search(r["access_token"])
        put(db,SEARCH_KEY,auth.seal(dict(id=c["id"],secret=c["secret"],refresh=r["refresh_token"])),315360000)
        db.run("DELETE FROM market_state WHERE k IN ('due','cooldown')")
        db.commit()
        global next_check
        next_check=0
        return redirect("/admin?search=connected",303)
    except Exception:
        return "Search Console connection failed. Check the API, site owner and read-only permission. Gmail is unchanged.",400


def fetch(host,path,body=None,token=None):
    headers={"User-Agent":"OneCallOnePro (onecallonepro@gmail.com)","Accept":"application/json"}
    if token:
        headers.update(Authorization="Bearer "+token)
        headers["Content-Type"]="application/json"
    conn=http.client.HTTPSConnection(host,timeout=6)
    try:
        conn.request("POST" if body else "GET",path,json.dumps(body) if body else None,headers)
        res=conn.getresponse()
        if res.status!=200:
            raise ValueError()
        return json.loads(res.read(2000000))
    finally:
        conn.close()


def search(token):
    end=datetime.now(timezone.utc).date()-timedelta(days=4)
    return fetch("www.googleapis.com","/webmasters/v3/sites/"+quote(SITE,safe="")+"/searchAnalytics/query",
                 dict(startDate=str(end-timedelta(days=27)),endDate=str(end),
                      dimensions=["query"],rowLimit=5000),token).get("rows",[])


def weather(area):
    place=fetch("api.zippopotam.us","/us/"+area)["places"][0]
    point="%.4f,%.4f"%(float(place["latitude"]),float(place["longitude"]))
    url=fetch("api.weather.gov","/points/"+point)["properties"]["forecast"]
    if not re.fullmatch(r"https://api\.weather\.gov/gridpoints/[A-Z0-9]+/\d+,\d+/forecast",url):
        raise ValueError()
    periods=fetch("api.weather.gov",url.split(".gov")[1])["properties"]["periods"][:4]
    if not periods or datetime.fromisoformat(periods[0]["endTime"])<=datetime.now(timezone.utc):
        raise ValueError()
    wet=any(re.search(r"rain|shower|thunderstorm|hail",p["shortForecast"],re.I) for p in periods)
    return dict(city=place["place name"],wet=wet,forecast=" / ".join(dict.fromkeys(p["shortForecast"] for p in periods)))


def analyze(pairs,rows,forecasts):
    result=[]
    for area,service in sorted(pairs):
        w=forecasts.get(area,{})
        words=set(re.findall("[a-z]+",service.lower()))-{"roof","roofing","and","other","the"}
        if "repair" in words:
            words.update(["leak","leaks","repairs"])
        if "replacement" in words or "re-roofing" in service.lower():
            words.update(["replace","replacement","reroof"])
        exact=city=0
        for row in rows:
            q=row["keys"][0].lower()
            if not words.intersection(re.findall("[a-z]+",q)):
                continue
            zips=re.findall(r"\b\d{5}\b",q)
            if area in zips:
                exact+=int(row["impressions"])
            elif not zips and w.get("city") and re.search(r"\b"+re.escape(w["city"].lower())+r"\b",q):
                city+=int(row["impressions"])
        wet=bool(w.get("wet") and words.intersection({"repair","inspection","gutters"}))
        if exact or city or wet:
            reason=f"{exact} ZIP mentions - {city} shared city impressions"
            if wet:
                reason+=" - NWS rain or storm forecast"
            result.append(dict(area=area,service=service,reason=reason,wet=wet,score=exact*2+city+5*wet))
    return sorted(result,key=lambda x:-x["score"])


def coverage(db):
    import acquisition
    return {(z,s) for c in acquisition.inventory(db) if c["ready"]
            for z in c["areas"] if re.fullmatch("[0-9]{5}",z) for s in c["services"]}


def save(db,report):
    import acquisition
    acquisition.serialize(db)
    pairs=coverage(db)
    now=time.time()
    created=0
    recent=db.run("""SELECT c.area FROM campaigns c JOIN market_drafts m ON m.id=c.id
        WHERE m.generated>?""",(now-86400,)).fetchall()
    seen={r["area"] for r in recent}
    for item in report["signals"]:
        if len(recent)+created>=3:
            break
        if item["area"] in seen:
            continue
        z,s=item["area"],item["service"]
        if (z,s) not in pairs or db.run("""SELECT 1 FROM campaigns c LEFT JOIN market_drafts m ON c.id=m.id
            WHERE c.area=? AND c.service=? AND (c.approved=1 OR m.generated>? OR (c.approved=0 AND COALESCE(m.dismissed,0)=0))""",
            (z,s,now-14*86400)).fetchone():
            continue
        tip="Planning for wet weather? Describe any signs of water entry." if item["wet"] else "Describe your project and preferred timing."
        copy=f"Need {s.lower()} in {z}? {tip} Compare local roofers and request a quote."
        key=uuid.uuid4().hex
        db.run("INSERT INTO campaigns(id,area,service,medium,copy_text,created,approved) VALUES(?,?,?,?,?,?,0)",
               (key,z,s,"organic",copy,acquisition.utc_now()))
        db.run("INSERT INTO market_drafts VALUES(?,?,?,0)",(key,item["reason"],now))
        seen.add(z)
        created+=1
        if created>=3:
            break
    report.update(checked=datetime.now(timezone.utc).isoformat()[:16],created=created)
    put(db,"report",json.dumps(report),7*86400)
    put(db,"due","yes",21600)
    db.commit()


def scan(db):
    pairs=coverage(db)
    encrypted=get(db,SEARCH_KEY)
    db.commit()
    rows=[]
    status="Not connected"
    if encrypted:
        try:
            c=auth.unseal({"encrypted":encrypted})
            token=auth.exchange(c,grant_type="refresh_token",refresh_token=c["refresh"])["access_token"]
            rows=search(token)
            status=f"{len(rows)} query rows - 28 days ending four days ago"
        except Exception:
            status="Unavailable - check site permission and Search Console API"
    forecasts={}
    for area in sorted({z for z,s in pairs}):
        try:
            forecasts[area]=weather(area)
        except Exception:
            continue
    signals=analyze(pairs,rows,forecasts)
    save(db,dict(site=SITE,terms=tracked_queries(rows),google=status,forecasts=forecasts,total=len({z for z,s in pairs}),signals=signals))


def wake(app,d,manual=False):
    global next_check
    if not manual and (os.getenv("RENDER_EXTERNAL_HOSTNAME")!="khadija-admin.onrender.com" or time.time()<next_check):
        return False
    if not LOCK.acquire(False):
        return False
    next_check=time.time()+300
    def run():
        try:
            with app.app_context():
                db=d()
                if get(db,"cooldown") or (not manual and get(db,"due")):
                    return
                put(db,"cooldown","yes",180)
                db.commit()
                scan(db)
        except Exception:
            app.logger.error("Growth scan failed")
        finally:
            LOCK.release()
    threading.Thread(target=run,daemon=True).start()
    return True
