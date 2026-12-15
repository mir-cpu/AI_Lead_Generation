"""Jobber authorization for explicitly mapped contractor accounts."""
import base64
import hashlib
import hmac
import http.client
import json
import os
import secrets
import time
from urllib.parse import urlencode

from flask import jsonify, request, abort, render_template
from cryptography.fernet import Fernet

CALLBACK = "/oauth/jobber/callback"


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS jobber_pending(
        state TEXT PRIMARY KEY, session_hash TEXT NOT NULL, expires DOUBLE PRECISION NOT NULL,
        cid TEXT NOT NULL UNIQUE REFERENCES contractors(id) ON DELETE CASCADE,
        verifier TEXT NOT NULL, account TEXT NOT NULL)""")
    db.run("""CREATE TABLE IF NOT EXISTS jobber_connection(
        cid TEXT PRIMARY KEY REFERENCES contractors(id) ON DELETE CASCADE,
        account TEXT NOT NULL UNIQUE, encrypted TEXT NOT NULL, expires DOUBLE PRECISION NOT NULL)""")
    db.commit()


def enabled():
    return os.getenv("KHADIJA_JOBBER_OAUTH")=="1"


def target(cid):
    if not enabled():
        return None
    try:
        mapping=json.loads(os.environ["JOBBER_ACCOUNTS"])
        value=mapping.get(cid)
        if isinstance(value,str) and value.strip() and list(mapping.values()).count(value)==1:
            return value
    except (KeyError,ValueError,AttributeError):
        pass
    return None


def cipher():
    return Fernet(os.environ["JOBBER_ENCRYPTION_KEY"].encode())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def callback():
    from growth import public_origin
    if not public_origin():
        raise ValueError()
    return public_origin()+CALLBACK


def exchange(**fields):
    body=urlencode(dict(fields,client_id=os.environ["JOBBER_CLIENT_ID"],
                       client_secret=os.environ["JOBBER_CLIENT_SECRET"]))
    conn=http.client.HTTPSConnection("api.getjobber.com",timeout=6)
    try:
        conn.request("POST","/api/oauth/token",body,{"Content-Type":"application/x-www-form-urlencoded"})
        response=conn.getresponse()
        if response.status!=200:
            raise ValueError()
        result=json.loads(response.read(32768))
        if not isinstance(result.get("access_token"),str) or not result["access_token"]:
            raise ValueError()
        return result
    finally:
        conn.close()


def save(db,cid,account,tokens):
    payload=dict(cid=cid,account=account,access_token=tokens["access_token"],
                 refresh_token=tokens["refresh_token"])
    if not payload["refresh_token"]:
        raise ValueError()
    encrypted=cipher().encrypt(json.dumps(payload).encode()).decode()
    expiry=time.time()+min(3600,int(tokens.get("expires_in",3600)))
    db.run("""INSERT INTO jobber_connection(cid,account,encrypted,expires) VALUES(?,?,?,?)
        ON CONFLICT(cid) DO UPDATE SET account=excluded.account,encrypted=excluded.encrypted,
        expires=excluded.expires""",(cid,account,encrypted,expiry))
    db.commit()


def connected(db,cid):
    account=target(cid)
    if account and db.run("SELECT cid FROM jobber_connection WHERE cid=? AND account=?",
                          (cid,account)).fetchone():
        return account


def access(db,cid):
    # Serialize refreshes so a rotated grant cannot be overwritten by another worker.
    if not db.pg:
        db.run("BEGIN IMMEDIATE")
    row=db.run("SELECT * FROM jobber_connection WHERE cid=?"+(" FOR UPDATE" if db.pg else ""),
               (cid,)).fetchone()
    if not row or row["account"]!=target(cid):
        raise ValueError()
    tokens=json.loads(cipher().decrypt(row["encrypted"].encode()))
    if tokens["cid"]!=cid or tokens["account"]!=row["account"]:
        raise ValueError()
    if row["expires"]<time.time()+120:
        updated=exchange(grant_type="refresh_token",refresh_token=tokens["refresh_token"])
        updated.setdefault("refresh_token",tokens["refresh_token"])
        save(db,cid,row["account"],updated)
        tokens=updated
    else:
        db.commit()
    return tokens


def register(app,d,current):
    @app.post("/api/contractors/<cid>/jobber-connect")
    def connect(cid):
        # The contractors middleware validates session and CSRF.
        session=current()
        db=d()
        account=target(cid)
        if not account or not db.pg or os.getenv("KHADIJA_JOBBER")!="1":
            abort(403)
        if not db.run("SELECT id FROM contractors WHERE id=? AND status='active'",(cid,)).fetchone():
            abort(404)
        if request.get_json(silent=True)=={"disconnect":True}:
            db.run("DELETE FROM jobber_pending WHERE cid=?",(cid,))
            db.run("DELETE FROM jobber_connection WHERE cid=?",(cid,))
            db.commit()
            return jsonify(removed=True)
        state=secrets.token_urlsafe(32)
        verifier=secrets.token_urlsafe(64)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        try:
            url="https://api.getjobber.com/api/oauth/authorize?"+urlencode(dict(
                response_type="code",client_id=os.environ["JOBBER_CLIENT_ID"],state=state,
                redirect_uri=callback(),code_challenge=challenge,code_challenge_method="S256"))
            encrypted=cipher().encrypt(verifier.encode()).decode()
            if not os.getenv("JOBBER_CLIENT_SECRET") or not os.getenv("JOBBER_VERSION"):
                raise ValueError()
        except (KeyError,ValueError):
            return jsonify(error="Check Jobber settings and HTTPS origin."),503
        db.run("DELETE FROM jobber_pending WHERE cid=? OR expires<?",(cid,time.time()))
        db.run("INSERT INTO jobber_pending VALUES(?,?,?,?,?,?)",
               (digest(state),session["h"],time.time()+600,cid,encrypted,account))
        db.commit()
        return jsonify(url=url)

    @app.get(CALLBACK)
    def landing():
        # A same-origin POST restores the existing Strict session after the external redirect.
        return render_template("jobber_return.html")

    @app.post(CALLBACK)
    def complete():
        import jobber
        session=current()
        if not session or not enabled() or os.getenv("KHADIJA_JOBBER")!="1":
            abort(403)
        body=request.get_json(silent=True)
        if not isinstance(body,dict) or not all(isinstance(body.get(k),str) and body[k] for k in ("state","code")):
            abort(400)
        db=d()
        pending=db.run("""DELETE FROM jobber_pending WHERE state=? AND session_hash=?
            AND expires>? RETURNING *""",(digest(body["state"]),session["h"],time.time())).fetchone()
        db.commit()
        if not pending or pending["account"]!=target(pending["cid"]):
            abort(403)
        try:
            verifier=cipher().decrypt(pending["verifier"].encode()).decode()
            tokens=exchange(grant_type="authorization_code",code=body["code"],
                            redirect_uri=callback(),code_verifier=verifier)
            account=jobber.graphql(tokens["access_token"],"query { account { id } }",{})["account"]["id"]
            if account!=pending["account"]:
                return jsonify(error="Wrong Jobber account. No connection saved."),409
            save(db,pending["cid"],account,tokens)
        except Exception:
            db.c.rollback()
            return jsonify(error="Connection failed. Check the app settings and reconnect."),502
        return jsonify(connected=True)
