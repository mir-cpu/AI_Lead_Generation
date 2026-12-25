"""Two independent, short-lived contact challenges. No provider traffic by default."""
import hashlib
import hmac
import os
import re
import secrets
import time

from flask import request, jsonify, render_template

def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS contact_checks(
        ref TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL,
        mail_ok INTEGER NOT NULL DEFAULT 0, sms_ok INTEGER NOT NULL DEFAULT 0,
        digest TEXT NOT NULL DEFAULT '', expires DOUBLE PRECISION NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0, sent DOUBLE PRECISION NOT NULL DEFAULT 0)""")

def begin(db,key):
    ref=secrets.token_urlsafe(24)
    db.run("""INSERT INTO contact_checks(ref,fingerprint) VALUES(?,?)
        ON CONFLICT(fingerprint) DO UPDATE SET ref=excluded.ref,mail_ok=0,sms_ok=0,
        digest='',expires=0,attempts=0,sent=0""",(ref,key))
    return ref

def pending(db,lid):
    return db.run("""SELECT 1 FROM contact_checks v JOIN quote_details q ON q.fingerprint=v.fingerprint
        WHERE q.lead_id=? AND (v.mail_ok=0 OR v.sms_ok=0)""",(lid,)).fetchone()

def trial():
    return os.getenv("KHADIJA_QUOTE_CODES") == "verify-trial"

def trial_auth():
    import base64
    key=os.environ["QUOTE_VERIFY_KEY_SID"]
    secret=os.environ["QUOTE_VERIFY_KEY_SECRET"]
    if not re.fullmatch("SK[0-9a-fA-F]{32}",key) or len(secret)<20:
        raise ValueError("Invalid Verify key")
    return base64.b64encode(f"{key}:{secret}".encode()).decode()

def verify_request(endpoint, fields):
    import channels, http.client, json
    from urllib.parse import urlencode
    service=os.environ["TWILIO_VERIFY_SERVICE_SID"]
    if not re.fullmatch(r"VA[0-9a-fA-F]{32}",service):
        raise ValueError("Invalid Verify service")
    auth=trial_auth()
    conn=http.client.HTTPSConnection("verify.twilio.com",timeout=8)
    try:
        conn.request("POST",f"/v2/Services/{service}/{endpoint}",urlencode(fields),
                     {"Authorization":"Basic "+auth,"Content-Type":"application/x-www-form-urlencoded"})
        res=conn.getresponse()
        if res.status not in (200,201):
            raise ValueError("Verify unavailable")
        data=json.loads(res.read(8192))
        if data.get("service_sid")!=service or data.get("to")!=os.environ["QUOTE_TEST_PHONE"]:
            raise ValueError("Unexpected verification")
        return data
    finally:
        conn.close()

def enabled(db):
    import channels, gmail_sender
    try:
        if trial():
            trial_auth()
            configured=(re.fullmatch("VA[0-9a-fA-F]{32}",os.environ["TWILIO_VERIFY_SERVICE_SID"])
                        and re.fullmatch("[+]1[0-9]{10}",os.environ["QUOTE_TEST_PHONE"])
                        and os.environ["QUOTE_TEST_EMAIL"].strip()
                        and os.getenv("QUOTE_CODE_DAILY_LIMIT")=="1")
        else:
            sid=os.environ["TWILIO_ACCOUNT_SID"]
            channels.twilio_credentials(sid)
            configured=(os.getenv("KHADIJA_QUOTE_CODES")=="approved" and os.getenv("TWILIO_FROM")
                        and re.fullmatch("AC[0-9a-fA-F]{32}",sid))
        return (db.pg and configured
                and int(os.getenv("QUOTE_CODE_DAILY_LIMIT","0"))>0
                and len(os.getenv("QUOTE_CODE_SECRET",""))>=32
                and bool(gmail_sender.active(db)))
    except (KeyError,ValueError):
        return False

def sign(ref,channel,code):
    return hmac.new(os.environ["QUOTE_CODE_SECRET"].encode(),
                    f"{ref}:{channel}:{code}".encode(),"sha256").hexdigest()

def notify(db,contact,channel,code,ref):
    import channels,gmail_sender
    if channel=="email":
        cfg=gmail_sender.unseal(gmail_sender.connection(db))
        db.commit()
        gmail_sender.send(cfg,contact,dict(subject="Confirm your Khadija roofing request",
            body=f"Your email code is {code}. It expires in 10 minutes. Enter it only on the Khadija verification page. If you did not request a quote, ignore this email."))
    else:
        channels.sms(contact,f"Khadija roofing request: your phone code is {code}. Expires in 10 minutes. Do not share this code.")

def register(app,d):
    app.jinja_env.globals["quote_codes_ready"]=lambda: not trial() and bool(enabled(d()))

    @app.get("/confirm-quote")
    def confirm_quote():
        return render_template("confirm_quote.html")

    @app.post("/quote-code")
    def verify_code():
        from landing_pages import allow_quote
        import json
        db=d()
        body=request.get_json(silent=True)
        if not isinstance(body,dict) or not allow_quote(db):
            return jsonify(error="Please wait five minutes before retrying."),429
        ref=body.get("ref")
        if not isinstance(ref,str) or not re.fullmatch(r"[A-Za-z0-9_-]{32}",ref):
            return jsonify(error="Open your original confirmation page."),400
        if not enabled(db):
            return jsonify(error="Verification is paused. Your request is saved but cannot be qualified. Bookmark this page and return when verification resumes."),503
        now=time.time()
        row=db.run("SELECT * FROM contact_checks WHERE ref=?"+(" FOR UPDATE" if db.pg else ""),(ref,)).fetchone()
        if not row:
            return jsonify(error="Request unavailable."),404
        if row["mail_ok"] and row["sms_ok"]:
            return jsonify(done=True)
        channel="sms" if row["mail_ok"] else "email"
        action=body.get("action")
        if action=="check":
            code=body.get("code","")
            if not isinstance(code,str) or not re.fullmatch("[0-9]{6}",code) or row["attempts"]>=5 or row["expires"]<=now:
                return jsonify(error="Enter six digits or request a fresh code if expired or locked."),400
            if row["digest"].startswith("VE"):
                if channel!="sms" or not trial():
                    return jsonify(error="Verification paused."),503
                try:
                    result=verify_request("VerificationCheck",{"VerificationSid":row["digest"],"Code":code})
                    valid=result.get("sid")==row["digest"] and result.get("status")=="approved"
                except Exception:
                    return jsonify(error="Cannot confirm this code right now."),503
            else:
                valid=hmac.compare_digest(row["digest"],sign(ref,channel,code))
            if not valid:
                db.run("UPDATE contact_checks SET attempts=attempts+1 WHERE ref=?",(ref,))
                db.commit()
                return jsonify(error="Incorrect code. Five failed attempts lock this code."),400
            col="mail_ok" if channel=="email" else "sms_ok"
            db.run(f"UPDATE contact_checks SET {col}=1,digest='',sent=0,expires=0 WHERE ref=?",(ref,))
            db.commit()
            return jsonify(done=channel=="sms",next_channel="sms")
        if action not in ("start","resend"):
            return jsonify(error="Invalid action."),400
        if action=="start" and row["expires"]>now and row["attempts"]<5:
            return jsonify(channel=channel)
        if row["sent"]+60>now:
            return jsonify(error="Wait a minute before requesting another code."),429
        key=row["fingerprint"]
        details=db.run("SELECT email,phone FROM quote_details WHERE fingerprint=?",(key,)).fetchone()
        if not details:
            waiting=db.run("SELECT details FROM market_requests WHERE id=?",(key,)).fetchone()
            if not waiting or not waiting["details"]:
                return jsonify(error="Please reload the page."),409
            details=json.loads(waiting["details"])
        contact=details["email"].lower() if channel=="email" else "+1"+re.sub("[^0-9]","",details["phone"])[-10:]
        if trial() and (details["email"].lower()!=os.environ["QUOTE_TEST_EMAIL"].lower()
                        or "+1"+re.sub("[^0-9]","",details["phone"])[-10:]!=os.environ["QUOTE_TEST_PHONE"]):
            return jsonify(error="Public verification is paused. Your request is saved."),503
        try:
            limit=int(os.environ.get("QUOTE_CODE_DAILY_LIMIT","0"))
        except ValueError:
            limit=0
        for scope,maximum in (("global",limit),(contact,3),("ip:"+str(request.remote_addr),10)):
            bucket=hashlib.sha256(f"verify:{channel}:{scope}:{int(now//86400)}".encode()).hexdigest()
            hits=db.run("""INSERT INTO quote_throttle(bucket,expires,hits) VALUES(?,?,1)
                ON CONFLICT(bucket) DO UPDATE SET hits=quote_throttle.hits+1 RETURNING hits""",
                (bucket,now+86400)).fetchone()["hits"]
            if hits>maximum:
                db.c.rollback()
                return jsonify(error="Verification sending limit reached. Try again tomorrow."),429
        code=f"{secrets.randbelow(1000000):06d}"
        remote=trial() and channel=="sms"
        digest=secrets.token_hex(32) if remote else sign(ref,channel,code)
        db.run("UPDATE contact_checks SET digest=?,expires=?,sent=?,attempts=0 WHERE ref=?",(digest,now+600,now,ref))
        db.commit()
        try:
            if remote:
                data=verify_request("Verifications",{"To":contact,"Channel":"sms"})
                if data.get("status")!="pending" or not re.fullmatch("VE[0-9a-fA-F]{32}",data["sid"]):
                    raise ValueError()
                db.run("UPDATE contact_checks SET digest=? WHERE ref=? AND digest=?",(data["sid"],ref,digest))
                db.commit()
            else:
                notify(db,contact,channel,code,ref)
        except Exception:
            db.c.rollback()
            db.run("UPDATE contact_checks SET digest='',expires=0 WHERE ref=? AND digest=?",(ref,digest))
            db.commit()
            return jsonify(error="Delivery failed. Check your details and retry in one minute."),503
        return jsonify(channel=channel)

