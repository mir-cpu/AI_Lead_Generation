"""Read-only growth checks. A local model can prioritize a bounded list of actions."""
import http.client
import json
import os
from datetime import datetime, timezone
import growth
import provider_metrics


def checks(metrics,content,capacity):
    sources={k:v for k,v in metrics.items() if not k.startswith("CTA ")}
    views,starts,quotes=[sum(v.get(key,0) for v in sources.values()) for key in ("view","start","quote")]
    paid=sources.get("Paid search",{})
    result={}
    if not content:
        result["Content"]="Review and publish a dedicated landing page."
    elif not content.get("faq") or any(not s.get("description") for s in content.get("services",[])):
        result["Content"]="Review service descriptions and homeowner questions before republishing."
    if content and (not growth.public_origin() or not content.get("seo",{}).get("description")):
        result["SEO"]="Check the approved site origin, sitemap and page description."
    if not any(k.startswith("Referral") and v.get("view") for k,v in sources.items()):
        result["Authority"]="No tagged referral visits this month. Check links and tracking on local listings."
    if not capacity:
        result["Ads"]="No remaining lead capacity. Review active campaigns before spending more."
    elif paid.get("view",0)>=10 and not paid.get("quote"):
        result["Ads"]="Review paid keywords and ZIP targeting before increasing spend."
    if starts>=5 and not quotes:
        result["Conversion"]="Test quote submission and check the ZIP and service validation messages."
    elif views>=10 and not starts:
        result["Conversion"]="Check form visibility and compare the two quote buttons."
    if content and not views:
        result["Site"]="No tracked page views. Verify the public link and event collection."
    return result,dict(views=views,starts=starts,quotes=quotes,paid_views=paid.get("view",0),capacity=capacity)


def prioritize(options,signals):
    if len(options)<2:
        return None
    conn=http.client.HTTPConnection("127.0.0.1",int(os.getenv("KHADIJA_OLLAMA_PORT","11434")),timeout=60)
    try:
        payload=dict(model="llama2:7b",stream=False,keep_alive=0,
            prompt="Choose one highest-priority check for improving qualified roofing requests. "
                   "Return JSON with key priority. Options: "+json.dumps(options)+" Metrics: "+json.dumps(signals),
            format={"type":"object","properties":{"priority":{"type":"string","enum":list(options)}},
                    "required":["priority"],"additionalProperties":False},
            options=dict(temperature=0,num_predict=30,num_ctx=1024))
        conn.request("POST","/api/generate",json.dumps(payload),{"Content-Type":"application/json"})
        res=conn.getresponse()
        if res.status!=200:
            return None
        data=json.loads(res.read(16384))
        answer=json.loads(data["response"])["priority"]
        return answer if data.get("done") and answer in options else None
    finally:
        conn.close()


def review(db,run=False):
    today=datetime.now(timezone.utc).date().isoformat()
    month=today[:7]
    traffic=growth.summary(db,month)
    monthly=provider_metrics.report(db,month)
    from delivery import summary
    reserved=summary(db,month)
    rows=db.run("""SELECT c.id,c.monthly_budget_cents,c.lead_price_cents,v.content_json
        FROM contractors c LEFT JOIN landing_pages p ON p.contractor_id=c.id AND p.status='published'
        LEFT JOIN landing_page_versions v ON v.landing_page_id=p.id AND v.is_published=1
        WHERE c.status='active'""").fetchall()
    history={row["contractor_id"]:row for row in db.run(
        "SELECT * FROM daily_priority WHERE day=?",(today,)).fetchall()}
    output={}
    if run:
        db.commit()
    for row in rows:
        cid=row["id"]
        remaining=max(0,row["monthly_budget_cents"]-reserved.get(cid,(0,0))[0])
        content=json.loads(row["content_json"]) if row["content_json"] else {}
        options,signals=checks(traffic.get(cid,{}),content,remaining//row["lead_price_cents"])
        sites=growth.partners(cid)
        inactive=[s for s in sites if not traffic.get(cid,{}).get("Referral / "+s,{}).get("view")]
        if inactive:
            options["Authority"]="Check tagged listings without recorded visits: "+", ".join(inactive)
        providers=monthly.get(cid,{})
        if providers.get("ads",{}).get("review") and "Ads" not in options:
            options["Ads"]="Inspect campaigns with spend, ten or more clicks and no attributed conversions."
        if providers.get("calls",{}).get("inbound",0)>0 and not providers["calls"]["completed"]:
            options["Site"]="Check the tracked call route. No inbound calls completed."
        choice=history[cid]["priority"] if cid in history else None
        if run and choice not in options:
            try:
                choice=prioritize(options,signals)
            except (KeyError,ValueError,OSError,TypeError,http.client.HTTPException):
                choice=None
            if choice:
                db.run("""INSERT INTO daily_priority(contractor_id,day,priority) VALUES(?,?,?)
                     ON CONFLICT(contractor_id) DO UPDATE SET day=excluded.day,priority=excluded.priority""",
                     (cid,today,choice))
                db.commit()
        output[cid]=dict(providers=providers,checks=options,priority=choice if choice in options else None)
    return output


if __name__=="__main__":
    if not (os.getenv("DATABASE_URL") or os.getenv("KHADIJA_DB")):
        raise SystemExit("Specify the intended database first.")
    import app
    with app.app.app_context():
        results=review(app.d(),run=True)
        print("Active contractors reviewed",len(results),"Local AI priorities",sum(bool(x["priority"]) for x in results.values()))
