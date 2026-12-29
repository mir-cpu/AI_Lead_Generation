"""Staff-only invitations. Only a digest of the emailed capability is persisted."""
import base64
import hashlib
import hmac
import io
import re
import secrets
import time
from urllib.parse import quote

from flask import redirect, render_template, request
import gmail_sender as mail


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS admin_invites(
        email TEXT PRIMARY KEY, digest TEXT UNIQUE, issuer TEXT NOT NULL,
        expires DOUBLE PRECISION NOT NULL, state TEXT NOT NULL)""")
    db.commit()


def register(app, d, current, limited, totp_ok, hash_pw, audit):
    def fields(*keys):
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) and all(isinstance(data.get(k), str) for k in keys) else {}

    @app.get("/admin/invitations")
    def manage_admins():
        session = current()
        if not session:
            return redirect("/login")
        rows = d().run("""SELECT email,state,expires FROM admin_invites
                          ORDER BY expires DESC LIMIT 50""").fetchall()
        return render_template("admin_access.html", staff=session, rows=rows, now=time.time())

    @app.post("/admin/invitations")
    def issue_invite():
        session = current()
        if not session or not hmac.compare_digest(request.headers.get("X-CSRF-Token","").encode(),
                                                   session["csrf"].encode()):
            return {"error":"Sign in again."}, 403
        db, actor = d(), session["email"]
        ip = request.remote_addr or "?"
        data = fields("email","action","code")
        email = data.get("email","").strip().lower()
        if (len(email)>254 or not re.fullmatch(r"[a-z0-9_+%-]+(?:[.][a-z0-9_+%-]+)*@[a-z0-9-]+(?:[.][a-z0-9-]+)+",email)
                or data.get("action") not in ("send","revoke")):
            return {"error":"Check the email address."}, 400
        if limited(db, "invite:"+actor, 8):
            return {"error":"Please wait five minutes."}, 429
        admin = db.run("SELECT * FROM admins WHERE email=?", (actor,)).fetchone()
        code = data["code"]
        step = re.fullmatch("[0-9]{6}",code) and totp_ok(admin["totp"],code,admin["last_step"])
        if not step or not db.run("UPDATE admins SET last_step=? WHERE email=? AND last_step<?",
                                   (step,actor,step)).rowcount:
            return {"error":"Enter a fresh code from your administrator authenticator."}, 403
        if db.run("SELECT 1 FROM admins WHERE email=?", (email,)).fetchone():
            return {"error":"Already an administrator. No changes made."}, 409
        if data["action"]=="revoke":
            if not db.run("""UPDATE admin_invites SET state='revoked',digest=NULL
                             WHERE email=? AND state='pending'""",(email,)).rowcount:
                return {"error":"No pending invitation."}, 409
            audit(db,actor,"admin_invite_revoked "+email,ip)
            return {"ok":True}
        sender = mail.connection(db)
        if not sender or sender["mode"]!="active" or sender["owner"]!="onecallonepro@gmail.com":
            return {"error":"Connect the One Call One Pro Gmail sender first."}, 503
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode()).hexdigest()
        db.run("""INSERT INTO admin_invites VALUES(?,?,?,?,'pending')
                  ON CONFLICT(email) DO UPDATE SET digest=excluded.digest,issuer=excluded.issuer,
                  expires=excluded.expires,state='pending'""",(email,digest,actor,time.time()+86400))
        audit(db,actor,"admin_invite_created "+email,ip)
        body = ("Welcome to One Call One Pro. You have been invited as a full administrator. "
                "Open this private link on a computer with your phone nearby. It expires in 24 hours.\n\n"
                "https://onecallonepro.com/admin/activate#"+token+
                "\n\nDo not forward this link. If unexpected, ignore it and contact the site owner.")
        try:
            sent = mail.send(mail.unseal(sender),email,dict(subject="Set up your One Call One Pro admin account",body=body))
        except mail.ERRORS:
            sent = False
        if not sent:
            db.run("UPDATE admin_invites SET digest=NULL,state='failed' WHERE digest=?",(digest,))
            audit(db,actor,"admin_invite_failed "+email,ip)
            return {"error":"Gmail did not confirm sending. Send a new invitation."}, 503
        return {"ok":True}

    @app.get("/admin/activate")
    def activate_page():
        return render_template("admin_access.html", staff=None)

    @app.post("/admin/activate")
    def activate_admin():
        db, ip = d(), request.remote_addr or "?"
        data = fields("token")
        if not re.fullmatch("[A-Za-z0-9_-]{43}",data.get("token","")):
            return {"error":"Open the complete link from your email."}, 400
        if limited(db,"activate:"+ip,20):
            return {"error":"Please wait five minutes."}, 429
        digest = hashlib.sha256(data["token"].encode()).hexdigest()
        row = db.run("""SELECT email FROM admin_invites WHERE digest=? AND state='pending'
                        AND expires>?""",(digest,time.time())).fetchone()
        invalid = {"error":"Link expired or already used. Ask for a new invitation."}, 410
        if not row:
            return invalid
        email = row["email"]
        if data.get("action")=="start":
            import qrcode
            secret = base64.b32encode(secrets.token_bytes(20)).decode()
            uri = "otpauth://totp/One%20Call%20One%20Pro:"+quote(email,safe="")+"?secret="+secret+"&issuer=One%20Call%20One%20Pro"
            buf = io.BytesIO()
            qrcode.make(uri).save(buf,format="PNG")
            # Each browser gets an independent key. Reopening the email cannot reveal a previous key.
            ticket = mail.cipher().encrypt((digest+secret).encode()).decode()
            return dict(email=email,qr=base64.b64encode(buf.getvalue()).decode(),ticket=ticket,secret=secret)
        data = fields("password","confirm","code","ticket")
        if not data or not 12<=len(data["password"])<=128 or data["password"]!=data["confirm"]:
            return {"error":"Use 12–128 characters and enter the same password twice."}, 400
        try:
            ticket = mail.cipher().decrypt(data["ticket"].encode(),ttl=900).decode()
        except mail.ERRORS:
            return {"error":"Setup expired. Reopen the email and scan the new code."}, 400
        if not ticket.startswith(digest) or len(ticket)!=96:
            return invalid
        secret = ticket[64:]
        step = re.fullmatch("[0-9]{6}",data["code"]) and totp_ok(secret,data["code"],0)
        if not step:
            return {"error":"Check the six digits and try the next code."}, 400
        pw = hash_pw(data["password"])
        if not db.run("""UPDATE admin_invites SET state='accepted',digest=NULL
                         WHERE digest=? AND state='pending' AND expires>?""",(digest,time.time())).rowcount:
            return invalid
        if not db.run("""INSERT INTO admins(email,pw,totp,last_step) VALUES(?,?,?,?)
                         ON CONFLICT(email) DO NOTHING""",(email,pw,secret,step)).rowcount:
            return invalid
        audit(db,email,"admin_invite_accepted",ip)
        return {"ok":True}
