"""Local previews only. No transport, credentials, or billing writes."""
from datetime import datetime, timezone
import hmac
import live_mail
import channels
from flask import jsonify, request


def now_utc():
    return datetime.now(timezone.utc).isoformat()


def init_delivery(db):
    live_mail.init(db)
    channels.init(db)
    db.run("""CREATE TABLE IF NOT EXISTS lead_reservations(
        lead_id TEXT PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
        contractor_id TEXT NOT NULL REFERENCES contractors(id),
        amount_cents INTEGER NOT NULL CHECK(amount_cents>0),
        month TEXT NOT NULL, qualified_at TEXT NOT NULL, actor TEXT NOT NULL)""")
    db.run("CREATE INDEX IF NOT EXISTS reserved_month ON lead_reservations(contractor_id,month)")
    db.run("""CREATE TABLE IF NOT EXISTS demo_outbox(
        lead_id TEXT PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
        recipients TEXT NOT NULL, company TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('Draft','Held','Simulated')),
        reason TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
        amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(amount_cents>=0),
        month TEXT NOT NULL DEFAULT '', actor TEXT NOT NULL DEFAULT '')""")
    db.run("CREATE INDEX IF NOT EXISTS demo_month ON demo_outbox(month,state)")


def prepare(db, lead_id, contractor_id, now):
    db.run("""INSERT INTO demo_outbox(lead_id,recipients,company,state,updated_at)
              SELECT ?,notification_emails,name,'Draft',? FROM contractors WHERE id=?""",
           (lead_id, now, contractor_id))


def reserve(db, lid, actor):
    # Caller holds the lead lock. Serialize competing leads on their common contractor.
    c = db.run("""SELECT c.* FROM contractors c JOIN leads l ON l.contractor_id=c.id
                  WHERE l.id=?""" + (" FOR UPDATE OF c" if db.pg else ""), (lid,)).fetchone()
    if not c or c["status"]!="active":
        return "Contractor must be active."
    import budget
    if budget.blocked(db,c["id"]):
        return "Monthly Stripe sandbox budget pending."
    if db.run("SELECT lead_id FROM lead_reservations WHERE lead_id=?", (lid,)).fetchone():
        return ""
    now=now_utc()
    month=now[:7]
    used=db.run("""SELECT COALESCE(SUM(amount_cents),0) AS total FROM lead_reservations
                   WHERE contractor_id=? AND month=?""",(c["id"],month)).fetchone()["total"]
    import budget_alert
    if used+c["lead_price_cents"]>c["monthly_budget_cents"]:
        budget_alert.queue(db,c,lid,month,c["monthly_budget_cents"]-used)
        return "Monthly budget insufficient. Delivery held. Retry qualification after funds are available."
    db.run("""INSERT INTO lead_reservations(lead_id,contractor_id,amount_cents,month,qualified_at,actor)
              VALUES(?,?,?,?,?,?)""",(lid,c["id"],c["lead_price_cents"],month,now,actor))
    budget_alert.queue(db,c,lid,month,c["monthly_budget_cents"]-used-c["lead_price_cents"])
    return ""


def summary(db, month):
    rows = db.run("""SELECT contractor_id, SUM(amount_cents) AS total, COUNT(*) AS n
        FROM lead_reservations WHERE month=? GROUP BY contractor_id""",(month,))
    return {r["contractor_id"]: (int(r["total"]),r["n"]) for r in rows}


def register_delivery(app, d, current):
    @app.get("/api/leads/<lid>/drafts")
    def drafts(lid):
        if not current():
            return jsonify(error="Unauthorized"),401
        return preview(d(),lid)

    live_mail.register(app,d,current,drafts)
    channels.register(app,d,current)

    @app.post("/api/leads/<lid>/simulate")
    def simulate(lid):
        session = current()
        if not session:
            return jsonify(error="Unauthorized"),401
        token = request.headers.get("X-CSRF-Token","")
        if not token.isascii() or not hmac.compare_digest(token,session["csrf"]):
            return jsonify(error="Forbidden"),403
        db = d()
        if not db.pg:
            db.run("BEGIN IMMEDIATE")
        if db.pg and (live_mail.gmail_sender.active(db) or live_mail.enabled() or any(channels.configured(db,k) for k in ("sms","checkout","jobber"))):
            return jsonify(error="Simulation unavailable when live email is enabled."),403
        # Serialize all simulated spend for this contractor, including different leads.
        row = db.run("""SELECT c.id,c.status,c.monthly_budget_cents,c.lead_price_cents,
            c.notification_emails,o.state,l.status AS followup
            FROM contractors c JOIN leads l ON l.contractor_id=c.id
            JOIN demo_outbox o ON o.lead_id=l.id WHERE l.id=?"""
            + (" FOR UPDATE OF c,l,o" if db.pg else ""), (lid,)).fetchone()
        if not row:
            return jsonify(error="No draft available."),404
        if row["state"]=="Simulated":
            return jsonify(state="Simulated", repeated=True)
        now = now_utc()
        reservation=db.run("SELECT month,amount_cents FROM lead_reservations WHERE lead_id=?",(lid,)).fetchone()
        month=reservation["month"] if reservation else ""
        price=reservation["amount_cents"] if reservation else 0
        reason = ""
        if row["status"]!="active":
            reason = "Contractor is not active."
        elif row["followup"]!="Qualified" or not reservation:
            return jsonify(error="Qualify the lead with available budget first."),409
        elif not row["notification_emails"].strip():
            reason = "Set a contractor notification email first."
        state = "Held" if reason else "Simulated"
        db.run("""UPDATE demo_outbox SET state=?,reason=?,updated_at=?,amount_cents=?,
            month=?,actor=?,recipients=? WHERE lead_id=?""",
            (state,reason,now,0 if reason else price,month,session["email"],row["notification_emails"],lid))
        db.commit()
        return jsonify(state=state,reason=reason)


def preview(db,lid):
    row = db.run("""SELECT o.*,l.customer_name,l.service,q.email,q.phone,q.zip,q.message
        FROM demo_outbox o JOIN leads l ON l.id=o.lead_id
        JOIN quote_details q ON q.lead_id=l.id WHERE l.id=?""",(lid,)).fetchone()
    if not row:
        return jsonify(error="No drafts for this request."),404
    meeting=db.run("SELECT starts,state FROM appointments WHERE lead_id=?",(lid,)).fetchone()
    scheduling="No appointment has been scheduled."
    if meeting:
        from datetime import datetime,timezone
        when=datetime.fromtimestamp(meeting["starts"],timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        scheduling=f"Appointment for {when} · {meeting['state']}."
        if meeting["state"]=="Requested":
            scheduling+=" This time still needs confirmation."
    attempts={a["kind"]:a["state"] for a in db.run(
        "SELECT kind,state FROM email_attempts WHERE lead_id=?",(lid,)).fetchall()}
    from marketplace_launch import demo_lead
    from dispatch import status
    demo=demo_lead(db,lid)
    actions={} if demo else channels.details(db,lid)[1]
    live=live_mail.enabled() and db.pg and not demo
    customer=live_mail.confirmation(row["company"],lid,scheduling) if db.run(
        "SELECT 1 FROM leads WHERE id=? AND status='Qualified'",(lid,)).fetchone() else None
    import contractor_mail
    return jsonify(automation=status(db,lid),contractor_inbox=contractor_mail.route(db,lid),demo=demo,actions=actions,live=live,gmail=bool(live_mail.gmail_sender.active(db)),external=bool(live_mail.gmail_sender.active(db)) or live or not demo and any(channels.configured(db,k) for k in ("sms","checkout","jobber")),attempts=attempts,state=row["state"], reason=row["reason"], updated=row["updated_at"],
        amount_cents=row["amount_cents"], messages=[
            dict(kind="Contractor", to=row["recipients"], subject="New roofing quote request",
                 body=(f"Reference {lid}\n{row['service']} in {row['zip']}\n"
                       f"{row['customer_name']}\n{row['phone']}\n{row['email']}\n\n{row['message']}\n\n{scheduling}")),
            dict(kind="Customer",to=row["email"],**customer) if customer else dict(kind="Customer", to=row["email"], subject="Your roofing request was received",
                 body=(f"Hello {row['customer_name']},\n\nWe saved your {row['service']} request "
                       f"for {row['company']}. Our team will review it before follow-up. "
                       f"{scheduling}\n\nReference {lid}"))])
