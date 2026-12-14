"""Explicit local SQLite launcher. Run python local_dev.py [--check] [--db auth.db]."""
import argparse
import getpass
import os
os.environ.pop("KHADIJA_LIVE_EMAIL",None)
from pathlib import Path
import sqlite3
import time

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", choices=["auth.db","contractor_dev.db"], default="contractor_dev.db")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    path = Path(__file__).resolve().with_name(args.db)
    if not path.is_file():
        parser.error("Missing local database. No file created.")
    print("Selected local database:", path)
    os.environ.pop("DATABASE_URL", None)
    os.environ["KHADIJA_DB"] = ":memory:" if args.check else str(path)
    for key in ("KHADIJA_DASH","KHADIJA_SECURE_COOKIES","TRUST_PROXY"):
        os.environ.pop(key, None)
    import app
    if not args.check:
        app.app.run(host="127.0.0.1", port=8000)
        return
    db = sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        row = db.execute("SELECT * FROM admins WHERE email=?", (input("Local admin email: ").strip().lower(),)).fetchone()
    finally:
        db.close()
    if not row:
        return print("No such account in the selected file. Check --db.")
    if row["locked_until"] > time.time():
        return print("Account temporarily locked. Wait before signing in.")
    if not app.check_pw(getpass.getpass("Local password: "),row["pw"]):
        return print("Password mismatch for this local account.")
    code = getpass.getpass("Current authenticator code: ").strip()
    step = app.totp_ok(row["totp"],code,0) if code.isascii() else None
    if not step:
        return print("Check the authenticator entry and device clocks.")
    print("Wait for a fresh code." if step <= row["last_step"] else "Credentials match. No login or database change made.")

if __name__ == "__main__":
    main()
