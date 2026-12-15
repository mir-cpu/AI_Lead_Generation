"""Admin-only integration checklist and optional independent monitoring worker."""
import argparse
import http.client
import os
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

from flask import abort, jsonify
import ai_copy
import channels
import growth
import growth_review
import jobber_auth
import live_mail
import provider_metrics
import scheduled_copy


def init(db):
    provider_metrics.init(db)
    scheduled_copy.init(db)
    db.run("""CREATE TABLE IF NOT EXISTS site_checks(
        path TEXT PRIMARY KEY, checked TEXT NOT NULL, status INTEGER NOT NULL,
        latency_ms INTEGER NOT NULL, ready INTEGER NOT NULL)""")
    db.commit()


def probe(host,path):
    start=time.monotonic()
    conn=http.client.HTTPSConnection(host,timeout=10)
    try:
        conn.request("GET",path,headers={"User-Agent":"Khadija-Site-Check/1.0"})
        response=conn.getresponse()
        content=response.read(512000)
        expected=b"ok" if path=="/healthz" else b'id="quote-form"'
        return response.status,int(response.status==200 and expected in content),round(1000*(time.monotonic()-start))
    except (OSError,http.client.HTTPException):
        return 0,0,round(1000*(time.monotonic()-start))
    finally:
        conn.close()


def monitor(db):
    origin=growth.public_origin()
    if not origin:
        return
    rows=db.run("""SELECT c.slug FROM contractors c JOIN landing_pages p ON p.contractor_id=c.id
        WHERE c.status='active' AND p.status='published'""").fetchall()
    db.commit()
    paths=["/healthz"]+["/roofing/"+quote(row["slug"],safe="") for row in rows]
    for path in paths:
        code,ready,latency=probe(urlsplit(origin).hostname,path)
        checked=datetime.now(timezone.utc).isoformat(timespec="seconds")
        db.run("""INSERT INTO site_checks(path,checked,status,latency_ms,ready) VALUES(?,?,?,?,?)
            ON CONFLICT(path) DO UPDATE SET checked=excluded.checked,status=excluded.status,
            latency_ms=excluded.latency_ms,ready=excluded.ready""",(path,checked,code,latency,ready))
        db.commit()
    for row in db.run("SELECT path FROM site_checks").fetchall():
        if row["path"] not in paths:
            db.run("DELETE FROM site_checks WHERE path=?",(row["path"],))
    db.commit()


def register(app,d,current):
    @app.get("/api/operations")
    def operations():
        if not current():
            abort(401)
        db=d()
        jobber="Off"
        if channels.configured(db,"jobber"):
            jobber="Pilot credentials configured"
            if jobber_auth.enabled():
                try:
                    jobber_auth.cipher()
                    jobber_auth.callback()
                    if not all(os.getenv(k) for k in ("JOBBER_CLIENT_ID","JOBBER_CLIENT_SECRET","JOBBER_VERSION")):
                        raise ValueError()
                    rows=db.run("SELECT id FROM contractors WHERE status='active'").fetchall()
                    linked=sum(bool(jobber_auth.connected(db,r["id"])) for r in rows)
                    jobber=f"OAuth · {linked} of {len(rows)} active contractors linked"
                except (ValueError,KeyError):
                    jobber="OAuth setup incomplete"
        sms="Off"
        if channels.configured(db,"sms"):
            rows=db.run("SELECT id AS contractor_id,contact_phone FROM contractors WHERE status='active'").fetchall()
            sms=f"Configured · {sum(bool(channels.recipient(r)) for r in rows)} matching opt-ins"
        payment="Off"
        if channels.configured(db,"checkout"):
            payment="Test credentials" if os.environ["STRIPE_SECRET_KEY"].startswith("sk_test_") else "Check key mode before use"
        return jsonify(services={
            "Storage":"PostgreSQL" if db.pg else "SQLite · external delivery disabled",
            "Resend":"Configured" if db.pg and live_mail.enabled() else "Off",
            "Twilio":sms,"Jobber":jobber,"Stripe Checkout":payment,
            "Hosted AI":"Metered drafts enabled" if ai_copy.hosted_enabled() else "Off",
            "Search indexing":"Public origin set" if growth.public_origin() else "Off"},
            sites=[dict(row) for row in db.run("SELECT * FROM site_checks ORDER BY ready,path").fetchall()])


def run():
    parser=argparse.ArgumentParser()
    parser.add_argument("--watch",action="store_true")
    args=parser.parse_args()
    if not (os.getenv("DATABASE_URL") or os.getenv("KHADIJA_DB")):
        raise SystemExit("Specify the intended database first.")
    import app
    last_review=None
    while True:
        try:
            with app.app.app_context():
                db=app.d()
                monitor(db)
                provider_metrics.sync(db)
                today=datetime.now(timezone.utc).date()
                if last_review!=today:
                    result=growth_review.review(db,run=True)
                    print("Reviewed active contractors",len(result),flush=True)
                    for cid,review in result.items():
                        scheduled_copy.draft(db,cid,review["checks"])
                    last_review=today
        except Exception:
            if not args.watch:
                raise
            print("Worker check failed. Verify service and database settings.",flush=True)
        if not args.watch:
            return
        time.sleep(3600)


if __name__=="__main__":
    run()
