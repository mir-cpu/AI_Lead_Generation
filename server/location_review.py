"""Approximate, advisory network location. No IP is sent to a lookup service."""
import hashlib, http.client, ipaddress, json, os, tempfile, threading
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen, Request
import time
from flask import request

BASE="https://unpkg.com/@ip-location-db/dbip-city-mmdb@2.3.2026060513/"
DIGESTS={4:"7235af9e1617c4d513980d7c8df8b60f1e2f3409f424b5fff25b89104316553b",
         6:"c2dc2ec42542cbcc2fdc6bd244684720bce376564967dcc287dd8152e211853f"}
ROOT=Path(os.getenv("OC_GEO_DIR",str(Path(tempfile.gettempdir())/"oc-dbip-202606")))
FILES=["dbip-city-ipv4.mmdb","dbip-city-ipv6.mmdb"]
readers={}

health="Not started"
def load():
    global health
    import maxminddb
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    for version,name in zip((4,6),FILES):
        if version in readers: continue
        target=ROOT/name
        if target.is_file():
            with target.open("rb") as f:
                valid=hashlib.file_digest(f,"sha256").hexdigest()==DIGESTS[version]
        else: valid=False
        if not valid:
            health=f"Starting IPv{version} download"
            with tempfile.TemporaryDirectory(dir=ROOT) as folder:
                temp=Path(folder)/name
                h=hashlib.sha256()
                with urlopen(Request(BASE+name,headers={"User-Agent":"OneCallOnePro/1.0"}),timeout=45) as r,temp.open("wb") as out:
                    while chunk:=r.read(262144):
                        h.update(chunk)
                        out.write(chunk)
                        health=f"Downloading IPv{version} ({out.tell()//1000000} MB)"
                        if out.tell()>80000000: raise ValueError()
                if h.hexdigest()!=DIGESTS[version]: raise ValueError("integrity")
                os.replace(temp,target)
        health=f"Opening IPv{version}"
        reader=maxminddb.open_database(str(target),mode=maxminddb.MODE_MMAP)
        health=f"Checking IPv{version}"
        if not reader.get("8.8.8.8" if version==4 else "2001:4860:4860::8888"):
            reader.close()
            raise ValueError("lookup")
        readers[version]=reader

def prepare():
    """Run during hosting build. Fail the build instead of shipping invalid data."""
    global ROOT
    ROOT=Path(__file__).resolve().parent/"geo_data"
    load()
    print("DB-IP ready for production: IPv4 and IPv6 test lookups passed",flush=True)


def start():
    global ROOT,health
    bundled=Path(__file__).resolve().parent/"geo_data"
    if all((bundled/name).is_file() for name in FILES):
        ROOT=bundled
        try:
            load()
            health="IPv4 and IPv6 lookups passed"
            return
        except Exception:
            health="Bundled data unavailable"

    if not any(os.getenv(k) for k in ("RENDER","RENDER_EXTERNAL_HOSTNAME","OC_GEO_DIR","KHADIJA_SECURE_COOKIES")): return
    def worker():
        global health
        for attempt,delay in enumerate((0,8,30,120,600,1800)):
            time.sleep(delay)
            health="Loading IP database"
            try:
                load()
                health="IPv4 and IPv6 lookups passed"
                return
            except Exception as exc:
                health="Attempt %d: %s %s"%(attempt+1,type(exc).__name__,getattr(exc,"code",""))
                print("Location database: "+health,flush=True)
    threading.Thread(target=worker,daemon=True).start()


def network(ip,expected):
    try:
        addr=ipaddress.ip_address(ip)
        addr=getattr(addr,"ipv4_mapped",None) or addr
        if not addr.is_global or addr.is_multicast or addr.version not in readers: return "Unavailable"
        row=readers[addr.version].get(str(addr)) or {}
        city=row.get("city","")
        if not city: return "Unavailable"
        label=", ".join(filter(None,[city,row.get("state1"),row.get("country_code")]))
        if not expected: return label+" · ZIP comparison unavailable"
        same=city.casefold()==expected.casefold() and row.get("state1")=="California" and row.get("country_code")=="US"
        return label+(" · same city" if same else " · different city, check context")
    except Exception: return "Unavailable"

def census(street,city,area):
    conn=http.client.HTTPSConnection("geocoding.geo.census.gov",timeout=3)
    try:
        params=urlencode(dict(street=street,city=city,state="CA",zip=area,benchmark="Public_AR_Current",format="json"))
        conn.request("GET","/geocoder/locations/address?"+params)
        res=conn.getresponse()
        if res.status!=200: return "Service unavailable"
        matches=json.loads(res.read(65536))["result"]["addressMatches"]
        if not matches: return "No street range found · review manually"
        if len(matches)!=1: return "Multiple possible matches · review manually"
        parts=matches[0]["addressComponents"]
        if parts.get("zip")==area and parts.get("state")=="CA" and parts.get("city","").casefold()==city.casefold():
            return "Street range, city and ZIP match"
        return "Address result differs · review manually"
    except Exception: return "Service unavailable"
    finally: conn.close()

def assess(info,area):
    from local_search import BAY_AREAS
    expected=next((city for city,zips in BAY_AREAS.items() if area in zips),None)
    city=info["property_city"]
    return dict(network=network(request.remote_addr,expected),
        city=("City matches ZIP" if expected.casefold()==city.casefold() else "Check city for ZIP · expected "+expected) if expected else "ZIP comparison unavailable",
        address=census(info["street"],city,area) if info.get("address_opt_in") else "No consent · manual review")
