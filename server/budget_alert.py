"""One Gmail warning per contractor and UTC budget month."""
import hashlib
import time

import budget
import gmail_sender
import live_mail
import marketplace_launch


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS budget_alerts(
        cid TEXT REFERENCES contractors(id) ON DELETE CASCADE,
        period TEXT NOT NULL, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
        updated DOUBLE PRECISION NOT NULL, PRIMARY KEY(cid,period))""")


def eligible(db,c,lid=None):
    if c["slug"] in ("abrc","moran","khadija-private-pilot-1217"):
        return False
    if c["id"] in {marketplace_launch.company_id(p["slug"]) for p in marketplace_launch.PROFILES}:
        return False
    if db.run("SELECT 1 FROM audit WHERE event=?",("demo_marketplace:"+c["id"],)).fetchone():
        return False
    if lid and marketplace_launch.demo_lead(db,lid) and not budget.enrolled(db,c["id"]):
        return False
    return c["status"]=="active" and not budget.blocked(db,c["id"])


def fingerprint(c,sender):
    return hashlib.sha256((sender+"\n"+c["contact_email"].strip().lower()).encode()).hexdigest()


def queue(db,c,lid,period,remaining):
    if not db.pg or remaining>=c["lead_price_cents"] or not eligible(db,c,lid):
        return
    sender=gmail_sender.active(db)
    if not sender or not live_mail.address(c["contact_email"].strip()):
        return
    db.run("""INSERT INTO budget_alerts VALUES(?,?,?,?,?)
           ON CONFLICT(cid,period) DO NOTHING""",
           (c["id"],period,fingerprint(c,sender),"Queued",time.time()))


def message(c,period,left,demo):
    prefix="[Demo] " if demo else ""
    note="This is a sandbox budget. No money was charged.\n\n" if demo else ""
    return dict(subject=prefix+"One Call One Pro | Monthly lead budget cannot cover another lead",
        body=note+f"""Hello {c['name']},

Your {period} UTC lead budget has ${left/100:,.2f} available out of ${c['monthly_budget_cents']/100:,.2f}.
Each qualified lead requires ${c['lead_price_cents']/100:,.2f}.

One Call One Pro will hold new leads that exceed your available budget. You can still follow up on previously assigned leads.

Review Billing & Payments at https://khadija-admin.onrender.com/portal or contact the One Call One Pro team about your next budget.

One Call One Pro Roofing Marketplace""")


def process(db):
    now=time.time()
    db.run("UPDATE budget_alerts SET state='Needs review' WHERE state='Processing' AND updated<?",(now-600,))
    task=db.run("SELECT * FROM budget_alerts WHERE state='Queued' ORDER BY updated LIMIT 1 FOR UPDATE SKIP LOCKED").fetchone()
    if not task:
        db.commit()
        return False
    cid,period=task["cid"],task["period"]
    update="UPDATE budget_alerts SET state=?,updated=? WHERE cid=? AND period=?"
    db.run(update,("Processing",now,cid,period))
    db.commit()
    state="Skipped"
    try:
        c=db.run("SELECT * FROM contractors WHERE id=? FOR UPDATE",(cid,)).fetchone()
        if c and period==budget.month() and eligible(db,c):
            used=db.run("""SELECT COALESCE(SUM(amount_cents),0) AS used FROM lead_reservations
                WHERE contractor_id=? AND month=?""",(cid,period)).fetchone()["used"]
            left=max(0,c["monthly_budget_cents"]-used)
            grant=gmail_sender.connection(db,True)
            if (left<c["lead_price_cents"] and grant and grant["mode"]=="active"
                    and fingerprint(c,grant["owner"])==task["fingerprint"]):
                gmail_sender.send(gmail_sender.unseal(grant),c["contact_email"].strip(),
                                  message(c,period,left,budget.sandbox_account(db,cid)))
                state="Accepted"
    except Exception:
        db.c.rollback()
        state="Needs review"
    db.run(update,(state,time.time(),cid,period))
    db.commit()
    return True
