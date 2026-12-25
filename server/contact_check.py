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

def enabled(db):
    import channels, gmail_sender
    try:
        sid=os.environ["TWILIO_ACCOUNT_SID"]
        channels.twilio_credentials(sid)
        return (db.pg and os.getenv("KHADIJA_QUOTE_CODES")=="approved"
                and int(os.getenv("QUOTE_CODE_DAILY_LIMIT","0"))>0
                and len(os.getenv("QUOTE_CODE_SECRET",""))>=32
                and re.fullmatch("AC[0-9a-fA-F]{32}",sid) and os.getenv("TWILIO_FROM")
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
    app.jinja_env.globals["quote_codes_ready"]=lambda: bool(enabled(d()))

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
            if not hmac.compare_digest(row["digest"],sign(ref,channel,code)):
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
        digest=sign(ref,channel,code)
        db.run("UPDATE contact_checks SET digest=?,expires=?,sent=?,attempts=0 WHERE ref=?",(digest,now+600,now,ref))
        db.commit()
        try:
            notify(db,contact,channel,code,ref)
        except Exception:
            db.c.rollback()
            db.run("UPDATE contact_checks SET digest='',expires=0 WHERE ref=? AND digest=?",(ref,digest))
            db.commit()
            return jsonify(error="Delivery failed. Check your details and retry in one minute."),503
        return jsonify(channel=channel)

