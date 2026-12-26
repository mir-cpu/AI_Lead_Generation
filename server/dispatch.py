"""Qualification outbox. External work is off unless explicitly enabled per contractor."""
import contractor_mail
import budget_alert
import hashlib
import json
import os
import threading
import time

import gmail_sender
import channels
import live_mail
from marketplace_launch import demo_lead

ORDER = ("email", "sms", "jobber", "checkout")
_lock = threading.Lock()
_pending = threading.Event()
_next_check = 0


def init(db):
    budget_alert.init(db)
    db.run("""CREATE TABLE IF NOT EXISTS qualification_tasks(
        lead_id TEXT REFERENCES leads(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
        created DOUBLE PRECISION NOT NULL, updated DOUBLE PRECISION NOT NULL,
        PRIMARY KEY(lead_id,kind))""")
    db.run("CREATE INDEX IF NOT EXISTS task_state ON qualification_tasks(state,created)")
    db.commit()


def status(db,lid):
    return {r["kind"]:r["state"] for r in db.run(
        "SELECT kind,state FROM qualification_tasks WHERE lead_id=?", (lid,))}


def policy(cid):
    try:
        config=json.loads(os.getenv("KHADIJA_AUTO_CHANNELS","{}"))
        kinds=config.get(cid)
    except (ValueError,AttributeError):
        return ()
    if not isinstance(kinds,list) or any(k not in ORDER for k in kinds):
        return ()
    return [k for k in ORDER if k in kinds]


def target(db,lid,kind):
    # Bind the queue item to the approved contractor, destination and reserved price.
    row=db.run("""SELECT c.id,c.slug,q.email AS homeowner,c.notification_emails,c.contact_email,c.contact_phone,
              r.amount_cents FROM leads l JOIN contractors c ON c.id=l.contractor_id
              JOIN lead_reservations r ON r.lead_id=l.id AND r.contractor_id=c.id
              JOIN quote_details q ON q.lead_id=l.id JOIN quote_permissions p ON p.lead_id=l.id
              JOIN demo_outbox o ON o.lead_id=l.id AND o.company=c.name
              WHERE l.id=? AND c.status='active' AND l.status='Qualified' AND o.state='Draft'""",
              (lid,)).fetchone()
    if not row:
        return None
    if kind=="gmail":
        sender=gmail_sender.active(db)
        if (not sender or not live_mail.address(row["homeowner"]) or
                row["slug"]=="khadija-private-pilot-1217"):
            return None
        dest=[sender,row["homeowner"],demo_lead(db,lid),contractor_mail.route(db,lid)]
    elif kind=="contractor_gmail":
        if not contractor_mail.ready(db,lid):
            return None
        dest=[gmail_sender.active(db),contractor_mail.route(db,lid)]
    elif demo_lead(db,lid):
        return None
    elif kind=="homeowner":
        if (not live_mail.homeowner_ready() or not live_mail.address(row["homeowner"])
                or row["slug"]=="khadija-private-pilot-1217"):
            return None
        dest=[row["homeowner"],os.environ["KHADIJA_FROM_EMAIL"]]
    elif kind not in policy(row["id"]):
        return None
    elif kind=="email":
        if not live_mail.enabled() or not row["notification_emails"]:
            return None
        dest=row["notification_emails"]
    else:
        if not channels.configured(db,kind):
            return None
        action=channels.details(db,lid)[1].get(kind)
        if not action or action.get("state"):
            return None
        dest=action
    return hashlib.sha256(json.dumps([row["id"],kind,row["amount_cents"],dest],
                                     sort_keys=True).encode()).hexdigest()


def enqueue(db,lid):
    if not db.pg:
        return
    row=db.run("SELECT contractor_id FROM lead_reservations WHERE lead_id=?",(lid,)).fetchone()
    if not row:
        return
    demo=demo_lead(db,lid)
    kinds=[] if demo else list(policy(row["contractor_id"]))
    if contractor_mail.ready(db,lid):
        kinds.append("contractor_gmail")
    if gmail_sender.active(db):
        kinds.append("gmail")
    elif not demo and live_mail.homeowner_ready():
        kinds.append("homeowner")
    for kind in kinds:
        key=target(db,lid,kind)
        now=time.time()
        db.run("""INSERT INTO qualification_tasks VALUES(?,?,?,?,?,?)
                  ON CONFLICT(lead_id,kind) DO NOTHING""",
               (lid,kind,key or "", "Queued" if key else "Not ready",now,now))


def process_one(db):
    import delivery
    now=time.time()
    db.run("""UPDATE qualification_tasks SET state='Needs review',updated=?
              WHERE state='Processing' AND updated<?""",(now,now-600))
    task=db.run("""SELECT * FROM qualification_tasks WHERE state='Queued'
                   ORDER BY created LIMIT 1 FOR UPDATE SKIP LOCKED""").fetchone()
    if not task:
        db.commit()
        return budget_alert.process(db)
    lid,kind=task["lead_id"],task["kind"]
    db.run("UPDATE qualification_tasks SET state='Processing',updated=? WHERE lead_id=? AND kind=?",
           (now,lid,kind))
    db.commit()
    state="Needs review"
    try:
        db.run("SELECT id FROM leads WHERE id=? FOR UPDATE",(lid,))
        db.run("""SELECT id FROM contractors WHERE id=(SELECT contractor_id FROM leads WHERE id=?)
                  FOR UPDATE""",(lid,))
        if time.time()-task["created"]>3600 or target(db,lid,kind)!=task["fingerprint"]:
            state="Skipped"
        else:
            if kind in ("gmail","contractor_gmail"):
                grant=gmail_sender.connection(db,True)
                if grant and grant["mode"]=="active" and target(db,lid,kind)==task["fingerprint"]:
                    preview=delivery.preview(db,lid).get_json()
                    result=live_mail.deliver(db,lid,"Customer" if kind=="gmail" else "Contractor","automatic",preview,
                                             gmail=gmail_sender.unseal(grant))
                else:
                    result=({},409)
            elif kind in ("email","homeowner"):
                preview=delivery.preview(db,lid).get_json()
                result=live_mail.deliver(db,lid,"Customer" if kind=="homeowner" else "Contractor","automatic",preview)
            else:
                result=channels.deliver(db,lid,kind,"automatic")
            if not isinstance(result,tuple):
                state=result.get_json()["state"]
    except Exception:
        db.c.rollback()
    db.run("UPDATE qualification_tasks SET state=?,updated=? WHERE lead_id=? AND kind=?",
           (state,time.time(),lid,kind))
    db.commit()
    return True


def wake(app,d,force=False):
    """Drain committed work without delaying the admin response. Resume on later traffic."""
    global _next_check
    if not force and time.monotonic()<_next_check:
        return
    if not os.getenv("KHADIJA_AUTO_CHANNELS") and not live_mail.homeowner_ready():
        if not d().pg or not gmail_sender.active(d()):
            return
    if force:
        _pending.set()
    if not _lock.acquire(blocking=False):
        return
    _pending.clear()
    _next_check=time.monotonic()+30
    def run():
        try:
            with app.app_context():
                db=d()
                if db.pg:
                    while process_one(db):
                        pass
        except Exception:
            app.logger.error("Qualification queue stopped. Check task states before intervening.")
        finally:
            _lock.release()
            if _pending.is_set():
                with app.app_context():
                    wake(app,d,force=True)
    try:
        threading.Thread(target=run,daemon=True).start()
    except RuntimeError:
        _lock.release()
