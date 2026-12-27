"""Approximate, advisory network location. No IP is sent to a lookup service."""
import base64, hashlib, http.client, ipaddress, json, os, shutil, tarfile, tempfile, threading
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen, Request
import time
from flask import request

ARCHIVE="https://registry.npmjs.org/@ip-location-db/dbip-city-mmdb/-/dbip-city-mmdb-2.3.2026060513.tgz"
CHECKSUM="zrTJXW4+5MpTCbdy0gFXDJxAvqBNsJB8alih0Kcy09BC7EP2SfPA2lZpuJZZjhO4UCcs/xg9qAkO8x5sAw84Ng=="
ROOT=Path(os.getenv("OC_GEO_DIR",str(Path(tempfile.gettempdir())/"oc-dbip-202606")))
FILES=["dbip-city-ipv4.mmdb","dbip-city-ipv6.mmdb"]
readers={}

health="Not started"
def load(source=ARCHIVE):
    global health
    import maxminddb
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    if not all((ROOT/f).is_file() for f in FILES):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            archive=Path(folder)/"geo.tgz"
            h=hashlib.sha512()
            health="Downloading IP database"
            with urlopen(Request(source, headers={"User-Agent":"OneCallOnePro/1.0"}),timeout=45) as r,archive.open("wb") as out:
                while chunk:=r.read(262144):
                    h.update(chunk)
                    out.write(chunk)
                    health="Downloading IP database (%d MB)"%(out.tell()//1000000)
                    if out.tell()>150_000_000: raise ValueError()
            if h.digest()!=base64.b64decode(CHECKSUM): raise ValueError()
            health="Extracting verified archive"
            with tarfile.open(archive,"r|gz",bufsize=131072) as tar:
                for item in tar:
                    if item.isfile() and item.name in ("package/"+f for f in FILES):
                        name=Path(item.name).name
                        with (Path(folder)/name).open("wb") as out:
                            shutil.copyfileobj(tar.extractfile(item),out)
                        os.replace(Path(folder)/name,ROOT/name)
    for version,name in zip((4,6),FILES):
        readers[version]=maxminddb.open_database(str(ROOT/name),mode=maxminddb.MODE_MMAP)

def start():
    if not any(os.getenv(k) for k in ("RENDER","RENDER_EXTERNAL_HOSTNAME","OC_GEO_DIR","KHADIJA_SECURE_COOKIES")): return
    def worker():
        global health
        for attempt,delay in enumerate((0,8,30,120,600,1800)):
            time.sleep(delay)
            health="Loading IP database"
            try:
                load(ARCHIVE if attempt%2==0 else ARCHIVE.replace("registry.npmjs.org","registry.yarnpkg.com"))
                if not all(readers[v].get(ip) for v,ip in [(4,"8.8.8.8"),(6,"2001:4860:4860::8888")]):
                    raise ValueError("lookup")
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
