"""Opt-in account-scoped reporting. Only monthly aggregates are retained."""
import hashlib
import http.client
import json
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlencode
import channels


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS provider_metrics(
        cid TEXT NOT NULL REFERENCES contractors(id) ON DELETE CASCADE, source TEXT NOT NULL,
        month TEXT NOT NULL, identity TEXT NOT NULL, checked TEXT NOT NULL, metrics TEXT NOT NULL,
        PRIMARY KEY(cid,source,month))""")
    db.commit()


def mapping(name,cid,pattern):
    try:
        accounts=json.loads(os.getenv(name,"{}"))
        value=accounts.get(cid)
        if isinstance(value,str) and re.fullmatch(pattern,value) and list(accounts.values()).count(value)==1:
            return value
    except (AttributeError,ValueError):
        pass
    return None


def phone(cid):
    return mapping("KHADIJA_CALL_NUMBERS",cid,r"\+[1-9][0-9]{7,14}")


def customer(cid):
    return mapping("KHADIJA_AD_ACCOUNTS",cid,r"[0-9]{10}")


def fetch(host,path,headers,body=None):
    conn=http.client.HTTPSConnection(host,timeout=10)
    try:
        conn.request("GET" if body is None else "POST",path,body,headers)
        res=conn.getresponse()
        if res.status!=200:
            raise ValueError()
        return json.loads(res.read(4000000))
    finally:
        conn.close()


def calls(number,month):
    sid=os.environ["TWILIO_ACCOUNT_SID"]
    if not re.fullmatch(r"AC[a-fA-F0-9]{32}",sid):
        raise ValueError()
    headers={"Authorization":"Basic "+channels.twilio_auth(sid)}
    root=f"/2010-04-01/Accounts/{sid}/Calls.json"
    path=root+"?"+urlencode({"To":number,"PageSize":100})+"&StartTime%3E="+month+"-01"
    total=complete=seconds=0
    for _ in range(20):
        result=fetch("api.twilio.com",path,headers)
        for call in result["calls"]:
            if call["to"]!=number or call["direction"]!="inbound":
                continue
            from email.utils import parsedate_to_datetime
            if not call["start_time"] or parsedate_to_datetime(call["start_time"]).astimezone(timezone.utc).strftime("%Y-%m")!=month:
                continue
            total+=1
            if call["status"]=="completed":
                complete+=1
                seconds+=int(call.get("duration") or 0)
        path=result.get("next_page_uri")
        if not path:
            return dict(inbound=total,completed=complete,seconds=seconds)
        if not path.startswith(root+"?"):
            raise ValueError()
    raise ValueError("Incomplete call report")


def ads(account,month):
    version=os.environ["GOOGLE_ADS_VERSION"]
    if not re.fullmatch("v[0-9]+",version):
        raise ValueError()
    token=fetch("oauth2.googleapis.com","/token",{"Content-Type":"application/x-www-form-urlencoded"},
        urlencode(dict(client_id=os.environ["GOOGLE_ADS_CLIENT_ID"],client_secret=os.environ["GOOGLE_ADS_CLIENT_SECRET"],
                       refresh_token=os.environ["GOOGLE_ADS_REFRESH_TOKEN"],grant_type="refresh_token")))["access_token"]
    headers={"Authorization":"Bearer "+token,"developer-token":os.environ["GOOGLE_ADS_DEVELOPER_TOKEN"],
             "Content-Type":"application/json"}
    if os.getenv("GOOGLE_ADS_MANAGER_ID"):
        headers["login-customer-id"]=os.environ["GOOGLE_ADS_MANAGER_ID"]
    query="""SELECT customer.id, customer.currency_code, campaign.id, metrics.clicks,
        metrics.cost_micros, metrics.conversions FROM campaign WHERE segments.date DURING THIS_MONTH"""
    stream=fetch("googleads.googleapis.com",f"/{version}/customers/{account}/googleAds:searchStream",
                 headers,json.dumps(dict(query=query)))
    if not isinstance(stream,list):
        raise ValueError()
    clicks=micros=conversions=0
    currency=None
    review=[]
    for batch in stream:
        if batch.get("error"):
            raise ValueError()
        for row in batch.get("results",[]):
            if str(row["customer"]["id"])!=account:
                raise ValueError()
            currency=row["customer"]["currencyCode"]
            metrics=row["metrics"]
            n=int(metrics.get("clicks",0))
            amount=int(metrics.get("costMicros",0))
            converted=float(metrics.get("conversions",0))
            clicks+=n
            micros+=amount
            conversions+=converted
            if n>=10 and amount>0 and converted==0:
                review.append(str(row["campaign"]["id"]))
    return dict(clicks=clicks,cost=round(micros/1000000,2),currency=currency or "",conversions=round(conversions,2),
                review=review[:10])


def sources(cid):
    return (("calls",phone(cid),calls),("ads",customer(cid),ads))


def identity(value):
    return hashlib.sha256(value.encode()).hexdigest()


def sync(db):
    now=datetime.now(timezone.utc)
    month=now.strftime("%Y-%m")
    contractors=db.run("SELECT id FROM contractors WHERE status='active'").fetchall()
    db.commit()
    for row in contractors:
        for source,value,reader in sources(row["id"]):
            if not value:
                continue
            try:
                metrics=reader(value,month)
            except (OSError,KeyError,TypeError,AttributeError,ValueError,http.client.HTTPException):
                metrics={"error":True}
            db.run("""INSERT INTO provider_metrics(cid,source,month,identity,checked,metrics)
                  VALUES(?,?,?,?,?,?) ON CONFLICT(cid,source,month) DO UPDATE SET
                  identity=excluded.identity,checked=excluded.checked,metrics=excluded.metrics""",
                  (row["id"],source,month,identity(value),now.isoformat(timespec="seconds"),json.dumps(metrics)))
            db.commit()


def report(db,month):
    result={}
    for row in db.run("SELECT * FROM provider_metrics WHERE month=?",(month,)).fetchall():
        cid=row["cid"]
        for source,value,_ in sources(cid):
            if source==row["source"] and value and identity(value)==row["identity"]:
                result.setdefault(cid,{})[source]=dict(json.loads(row["metrics"]),checked=row["checked"])
    return result
