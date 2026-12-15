"""Isolated rehearsal. Never import this module into the production app."""
import base64
import os
os.environ.pop("KHADIJA_AUTO_DRAFT_IDS",None)
os.environ.pop("KHADIJA_REFERRAL_SITES",None)
os.environ.pop("KHADIJA_AD_ACCOUNTS",None)
os.environ.pop("KHADIJA_CALL_NUMBERS",None)
os.environ.pop("KHADIJA_JOBBER_OAUTH",None)
os.environ.pop("KHADIJA_JOBBER",None)
os.environ.pop("KHADIJA_HOSTED_AI",None)
os.environ.pop("KHADIJA_LIVE_EMAIL",None)
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time


def main():
    if "app" in sys.modules:
        raise RuntimeError("Run demo.py in a fresh Python process.")
    with tempfile.TemporaryDirectory(prefix="khadija-demo-") as temp:
        for key in ("DATABASE_URL","KHADIJA_DASH","KHADIJA_SECURE_COOKIES","TRUST_PROXY"):
            os.environ.pop(key,None)
        os.environ["KHADIJA_DB"] = str(Path(temp)/"demo.db")
        os.environ["KHADIJA_OLLAMA_PORT"]="11434"
        import app as server
        from werkzeug.serving import make_server
        password=secrets.token_urlsafe(14)
        secret=base64.b32encode(os.urandom(20)).decode()
        email="demo@example.test"
        with server.app.app_context():
            db=server.d()
            db.run("INSERT INTO admins(email,pw,totp) VALUES(?,?,?)",(email,server.hash_pw(password),secret))
            db.commit()
            token=server.new_session(db,db.run("SELECT id FROM admins").fetchone()["id"])
        client=server.app.test_client()
        client.set_cookie("sid",token)
        headers={"X-CSRF-Token":client.get("/api/me").json["csrf"]}
        result=client.post("/api/contractors",headers=headers,json=dict(
            name="Canyon Ridge Roofing",slug="canyon-ridge",license="123456",
            tagline="Roofing projects in the Valley",contact_email="info@example.test",
            contact_phone="602-555-0142",website_url="https://example.test",
            services="Roof Repair, Roof Replacement",service_areas="85004, 85016",
            notification_emails="quotes@example.test",monthly_budget_cents=50000,lead_price_cents=5000))
        if result.status_code!=201:
            raise RuntimeError(result.json)
        changed=client.patch("/api/contractors/"+result.json["id"],headers=headers,json={"status":"active"})
        if changed.status_code!=200:
            raise RuntimeError(changed.json)
        client.post("/logout",headers=headers)
        if "--check" in sys.argv:
            r=client.post("/login",json=dict(email=email,password=password,code=server.totp_at(secret,int(time.time()//30))))
            if r.status_code!=200 or client.get("/api/dashboard").json["contractors"][0]["status"]!="active":
                raise RuntimeError("Demo sign-in failed")
            print("PASS: isolated sign-in and fictional active contractor")
            return
        process=None
        httpd=make_server("127.0.0.1",8055,server.app,threaded=True)
        try:
            try:
                with socket.create_connection(("127.0.0.1",11434),timeout=2):
                    pass
            except OSError:
                try:
                    process=subprocess.Popen(["ollama","serve"],env=dict(os.environ,
                        OLLAMA_HOST="127.0.0.1:11434",OLLAMA_NO_CLOUD="1"),
                        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                except OSError:
                    print("Ollama unavailable. Template mode will work.")
            print("Local demo only. Fictional data resets on exit. Stop with Ctrl+C.")
            print("http://127.0.0.1:8055/login",email,"Temporary password",password,flush=True)
            def codes():
                while True:
                    step=int(time.time()//30)
                    print("Temporary demo code",server.totp_at(secret,step),flush=True)
                    time.sleep(max(0.1,(step+1)*30-time.time()))
            threading.Thread(target=codes,daemon=True).start()
            httpd.serve_forever()
        finally:
            httpd.server_close()
            if process and process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


if __name__=="__main__":
    main()
