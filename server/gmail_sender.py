"""One staff-authorized Gmail sender. Client secrets and refresh grants never go to the browser."""
import base64
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import time
from email.message import EmailMessage
from email.policy import SMTP
from urllib.parse import urlencode

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from flask import abort, jsonify, redirect, request

SCOPE = "https://www.googleapis.com/auth/gmail.send"
CALLBACK = "/oauth/gmail/callback"


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS gmail_authorization(
        slot TEXT PRIMARY KEY, encrypted TEXT NOT NULL, owner TEXT NOT NULL,
        expires DOUBLE PRECISION NOT NULL, mode TEXT NOT NULL)""")
    db.commit()


def cipher():
    key=os.environ.get("GMAIL_ENCRYPTION_KEY") or os.environ.get("JOBBER_ENCRYPTION_KEY","")
    raw=base64.urlsafe_b64decode(key.encode())
    if len(raw)!=32:
        raise ValueError("Missing storage key")
    return Fernet(base64.urlsafe_b64encode(HKDF(algorithm=hashes.SHA256(),length=32,
        salt=None,info=b"khadija-gmail-v1").derive(raw)))


def seal(value):
    return cipher().encrypt(json.dumps(value).encode()).decode()


def unseal(row):
    return json.loads(cipher().decrypt(row["encrypted"].encode()))


def callback():
    from growth import public_origin
    origin=public_origin()
    if not origin and os.getenv("RENDER_EXTERNAL_HOSTNAME")=="khadija-admin.onrender.com":
        origin="https://khadija-admin.onrender.com"
    return origin+CALLBACK if origin else ""


def connection(db,lock=False):
    return db.run("SELECT * FROM gmail_authorization WHERE slot='sender'"+
                  (" FOR UPDATE" if lock and db.pg else "")).fetchone()


def active(db):
    row=connection(db)
    return row["owner"] if row and row["mode"]=="active" else ""


def google(host,path,data=None,token=None):
    conn=http.client.HTTPSConnection(host,timeout=8)
    headers={"Accept":"application/json"}
    if token:
        headers["Authorization"]="Bearer "+token
    if data:
        headers["Content-Type"]="application/json" if token else "application/x-www-form-urlencoded"
    try:
        conn.request("POST" if data else "GET",path,data,headers)
        res=conn.getresponse()
        if res.status!=200:
            raise ValueError("Provider rejected request")
        return json.loads(res.read(32768))
    finally:
        conn.close()


def exchange(client,**params):
    return google("oauth2.googleapis.com","/token",urlencode(dict(
        client_id=client["id"],client_secret=client["secret"],**params)))


def send(config,recipient,message):
    from live_mail import address
    if not address(recipient):
        raise ValueError("Invalid recipient")
    mail=EmailMessage(policy=SMTP)
    # Enable only after confirming inbound routing and, for From, Gmail send-as.
    mode=os.getenv("ONECALL_MAILBOX_MODE","")
    mailbox="hello@onecallonepro.com"
    sender=config["email"]
    if sender=="rooferskhadija@gmail.com" and mode in ("reply","verified-alias"):
        mail["Reply-To"]="OneCallOnePro <"+mailbox+">"
        if mode=="verified-alias":
            sender=mailbox
    mail["From"]="OneCallOnePro <"+sender+">"
    if sender=="onecallonepro@gmail.com":
        mail["Reply-To"]=mail["From"]
    mail["To"]=recipient
    from email.utils import formatdate, make_msgid
    mail["Date"]=formatdate(localtime=False)
    mail["Message-ID"]=make_msgid(domain="onecallonepro.com")
    mail["Subject"]=message["subject"]
    mail.set_content(message["body"])
    raw=base64.urlsafe_b64encode(mail.as_bytes()).decode()
    token=exchange(config,grant_type="refresh_token",refresh_token=config["refresh"])["access_token"]
    return google("gmail.googleapis.com","/gmail/v1/users/me/messages/send",
                  json.dumps({"raw":raw}),token)["id"]


def message(demo,company,reference):
    if demo:
        return dict(subject="[Demo] Your roofing request was qualified",
            body=f"This is a demonstration of OneCallOnePro by Khadija Inc.. Your sample request for {company} "
                 "was marked qualified. No visit, contractor follow-up or payment has been arranged.\n\n"
                 f"Reference {reference}")
    return dict(subject="OneCallOnePro reviewed your roofing request",
        body=f"OneCallOnePro reviewed and qualified your request for {company}. The contractor can follow up "
             "using the contact details you provided. This email does not confirm an appointment.\n\n"
             f"Reference {reference}\nOneCallOnePro by Khadija Inc.")


ERRORS=(InvalidToken,KeyError,ValueError,TypeError,OSError,http.client.HTTPException)


def register(app,d,current):
    @app.route("/api/gmail",methods=["GET","POST"])
    def gmail_settings():
        admin=current()
        if not admin:
            abort(401)
        db=d()
        if request.method=="GET":
            row=connection(db)
            try:
                cipher()
                ready=bool(db.pg and callback())
            except ERRORS:
                ready=False
            return jsonify(ready=ready,callback=callback(),mode=row["mode"] if row else "off",
                           sender=row["owner"] if row else "")
        if not hmac.compare_digest(request.headers.get("X-CSRF-Token","").encode(),admin["csrf"].encode()):
            abort(403)
        body=request.get_json(silent=True)
        if not db.pg or not callback() or not isinstance(body,dict):
            return jsonify(error="Check PostgreSQL and public origin."),400
        action=body.get("action")
        row=connection(db,True)
        if action=="disconnect":
            db.run("DELETE FROM gmail_authorization")
            db.commit()
            return jsonify(ok=True)
        if action in ("connect","renew","brand"):
            client=body.get("id")
            secret=body.get("secret")
            renewal={}
            if action in ("renew","brand"):
                import contractor_mail
                if action=="brand" and (not row or row["owner"]!=contractor_mail.SENDER):
                    return jsonify(error="Unexpected current sender."),409
                if not row or row["mode"]!="active" or body.get("sender")!=row["owner"]:
                    return jsonify(error="Refresh the sender settings."),409
                try:
                    config=unseal(row)
                    client,secret=config["id"],config["secret"]
                    renewal=dict(brand=action=="brand",owner=row["owner"],version=hashlib.sha256(row["encrypted"].encode()).hexdigest())
                except ERRORS:
                    return jsonify(error="Check sender settings."),503
            elif row and row["mode"]=="active":
                return jsonify(error="Use Renew Gmail access."),409
            if not (isinstance(client,str) and re.fullmatch(r"[A-Za-z0-9_-]{5,150}\.apps\.googleusercontent\.com",client)
                    and isinstance(secret,str) and 10<=len(secret)<=240):
                return jsonify(error="Choose the Google web client JSON."),400
            state=secrets.token_urlsafe(32)
            verifier=secrets.token_urlsafe(48)
            challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            try:
                encrypted=seal(dict(id=client,secret=secret,verifier=verifier,**renewal))
            except ERRORS:
                return jsonify(error="Check encryption settings."),503
            db.run("DELETE FROM gmail_authorization WHERE slot!='sender'")
            db.run("INSERT INTO gmail_authorization VALUES(?,?,?,?,?)",
                   (hashlib.sha256(state.encode()).hexdigest(),encrypted,admin["h"],time.time()+600,"pending"))
            db.commit()
            return jsonify(url="https://accounts.google.com/o/oauth2/v2/auth?"+urlencode(dict(
                client_id=client,response_type="code",redirect_uri=callback(),state=state,
                access_type="offline",prompt="consent select_account",scope="openid email "+SCOPE,
                code_challenge=challenge,code_challenge_method="S256")))
        if not row or body.get("sender")!=row["owner"]:
            return jsonify(error="Refresh the sender settings."),409
        if action=="rehearse" and row["mode"]=="active" and row["owner"]=="onecallonepro@gmail.com":
            import mail_rehearsal
            if db.run("SELECT 1 FROM audit WHERE event='gmail_rehearsal' AND ts>?",(time.time()-3600,)).fetchone():
                return jsonify(error="Check the inbox. Limit one practice run per hour."),429
            db.run("INSERT INTO audit VALUES(?,?,?,?)",(time.time(),admin["email"],"gmail_rehearsal",request.remote_addr))
            db.commit()
            try:
                return jsonify(ok=True,reference=mail_rehearsal.run(db))
            except ERRORS:
                return jsonify(error="Practice incomplete. Check both messages before retrying."),502
        if action=="selfcheck" and row["mode"]=="active":
            if db.run("SELECT 1 FROM audit WHERE event='gmail_selfcheck' AND ts>?",(time.time()-300,)).fetchone():
                return jsonify(error="Wait five minutes before another check."),429
            db.run("INSERT INTO audit VALUES(?,?,?,?)",(time.time(),admin["email"],"gmail_selfcheck",request.remote_addr))
            db.commit()
            try:
                receipt=send(unseal(row),row["owner"],dict(subject="Khadija Gmail delivery check",
                    body="This is a sender-only test from OneCallOnePro by Khadija Inc.. No homeowner or contractor was contacted."))
                if not receipt:
                    raise ValueError()
            except ERRORS:
                return jsonify(error="Check the sender mailbox before retrying."),502
            return jsonify(ok=True)
        if action=="test" and row["mode"]=="connected":
            db.run("UPDATE gmail_authorization SET mode='checking' WHERE slot='sender'")
            db.commit()
            try:
                receipt=send(unseal(row),row["owner"],message(True,"Khadija Test Contractor","TEST"))
                if not receipt:
                    raise ValueError()
            except ERRORS:
                return jsonify(error="Test unconfirmed. Check Sent before reconnecting."),502
            db.run("UPDATE gmail_authorization SET mode='tested' WHERE slot='sender' AND encrypted=? AND mode='checking'",
                   (row["encrypted"],))
        elif action=="activate" and row["mode"] in ("tested","paused"):
            db.run("UPDATE gmail_authorization SET mode='active' WHERE slot='sender'")
        elif action=="pause" and row["mode"]=="active":
            db.run("UPDATE gmail_authorization SET mode='paused' WHERE slot='sender'")
        else:
            return jsonify(error="Complete a sender test first or refresh the page."),409
        db.run("INSERT INTO audit VALUES(?,?,?,?)",(time.time(),admin["email"],"gmail_"+action,request.remote_addr))
        db.commit()
        return jsonify(ok=True)

    @app.get(CALLBACK)
    def gmail_bridge():
        # Start a same-origin request so Strict admin cookies never need loosening.
        return """<!doctype html><title>Connecting Google</title>
        <p>Completing Google authorization...</p><form method="post" action="/oauth/gmail/callback"></form>
        <script>
        const form=document.forms[0], args=new URLSearchParams(location.search);
        history.replaceState(null,'',location.pathname);
        for(const name of ['code','state']){
          const field=document.createElement('input');field.type='hidden';field.name=name;
          field.value=args.get(name)||'';form.append(field)
        }
        form.submit()
        </script>"""

    @app.post(CALLBACK)
    def gmail_callback():
        admin=current()
        if not admin:
            return redirect("/login",303)
        db=d()
        if request.form.get("state","").startswith("search-"):
            import market_signals
            return market_signals.finish(db,admin)
        state=hashlib.sha256(request.form.get("state","").encode()).hexdigest()
        pending=db.run("""DELETE FROM gmail_authorization WHERE slot=? AND owner=? AND expires>?
                          AND mode='pending' RETURNING *""",(state,admin["h"],time.time())).fetchone()
        db.commit()
        if not pending or not request.form.get("code"):
            return redirect("/admin?gmail=failed",303)
        try:
            client=unseal(pending)
            brand=client.pop("brand",False)
            owner=client.pop("owner",None)
            version=client.pop("version",None)
            result=exchange(client,code=request.form["code"],redirect_uri=callback(),
                            grant_type="authorization_code",code_verifier=client.pop("verifier"))
            if SCOPE not in result["scope"].split() or any(s.startswith("https://www.googleapis.com/auth/gmail.") and s!=SCOPE for s in result["scope"].split()):
                raise ValueError()
            identity=google("openidconnect.googleapis.com","/v1/userinfo",token=result["access_token"])
            email=identity["email"].lower()
            if identity.get("email_verified") is not True or not re.fullmatch(r"[a-z0-9._+-]+@gmail\.com",email):
                raise ValueError()
            client.update(email=email,refresh=result["refresh_token"])
            if not client["refresh"]:
                raise ValueError()
            if owner:
                import contractor_mail
                expected=contractor_mail.BRAND_SENDER if brand else owner
                if email!=expected or result.get("refresh_token_expires_in"):
                    raise ValueError()
                check=exchange(client,grant_type="refresh_token",refresh_token=client["refresh"])
                if SCOPE not in check["scope"].split() or not check["access_token"]:
                    raise ValueError()
            encrypted=seal(client)
        except ERRORS:
            return redirect("/admin?gmail=failed",303)
        if owner:
            old=connection(db,True)
            if not old or old["mode"]!="active" or old["owner"]!=owner or hashlib.sha256(old["encrypted"].encode()).hexdigest()!=version:
                return redirect("/admin?gmail=failed",303)
            if brand:
                if owner!=contractor_mail.SENDER:
                    return redirect("/admin?gmail=failed",303)
                try:
                    for sample in (message(False,"Example Roofing","TEST-OC-HOME"),
                                   dict(subject="New roofing quote request",body="Reference TEST-OC-PRO\nRoof Repair in 94550\nFictional homeowner\n408-555-0100\nexample@example.com\n\nTest roof repair only.")):
                        if not send(client,owner,dict(subject="[Test only] "+sample["subject"],
                                body="Fictional delivery check. No contact or action required.\n\n"+sample["body"])):
                            raise ValueError()
                except ERRORS:
                    db.c.rollback()
                    return redirect("/admin?gmail=failed",303)
            db.run("UPDATE gmail_authorization SET encrypted=?,owner=? WHERE slot='sender'",(encrypted,email))
            db.run("INSERT INTO audit VALUES(?,?,?,?)",(time.time(),admin["email"],"gmail_sender_changed" if brand else "gmail_renewed",request.remote_addr))
            db.commit()
            return redirect("/admin?gmail=renewed",303)
        db.run("""INSERT INTO gmail_authorization VALUES('sender',?,?,0,'connected')
                  ON CONFLICT(slot) DO UPDATE SET encrypted=excluded.encrypted,
                  owner=excluded.owner,mode='connected'""",(encrypted,email))
        db.run("INSERT INTO audit VALUES(?,?,?,?)",(time.time(),admin["email"],"gmail_connected",request.remote_addr))
        db.commit()
        return redirect("/admin?gmail=connected",303)

