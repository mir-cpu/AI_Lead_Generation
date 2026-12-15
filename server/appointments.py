"""Optional 30-minute appointment requests, scoped to the quote's contractor."""
import time
import uuid
from flask import request, jsonify, abort


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS appointments(
        id TEXT PRIMARY KEY, cid TEXT NOT NULL REFERENCES contractors(id) ON DELETE CASCADE,
        starts BIGINT NOT NULL, lead_id TEXT UNIQUE REFERENCES leads(id) ON DELETE CASCADE,
        state TEXT NOT NULL CHECK(state IN ('Open','Requested','Confirmed','Canceled')),
        UNIQUE(cid,starts))""")
    db.commit()


def available(db,cid):
    return [dict(row) for row in db.run("""SELECT id,starts FROM appointments
        WHERE cid=? AND starts>? AND state='Open' ORDER BY starts LIMIT 60""",
        (cid,int(time.time()))).fetchall()]


def reserve(db,cid,lid,slot):
    return isinstance(slot,str) and len(slot)==32 and db.run("""UPDATE appointments
        SET lead_id=?,state='Requested' WHERE id=? AND cid=? AND starts>? AND state='Open'""",
        (lid,slot,cid,int(time.time()))).rowcount==1


def register(app,d):
    # All routes here use the existing contractor session and CSRF middleware.
    @app.route("/api/contractors/<cid>/appointments",methods=["GET","POST"])
    def calendar(cid):
        db=d()
        if request.method=="GET":
            return jsonify([dict(r) for r in db.run("""SELECT a.id,a.starts,a.state,l.customer_name,
                l.status AS stage,l.service FROM appointments a LEFT JOIN leads l ON l.id=a.lead_id
                WHERE a.cid=? AND a.starts>? ORDER BY a.starts""",(cid,int(time.time())-86400)).fetchall()])
        data=request.get_json(silent=True)
        if not isinstance(data,dict):
            abort(400)
        now=int(time.time())
        if data.get("action")=="open":
            starts=data.get("starts")
            if type(starts)!=int or not now<starts<=now+366*86400 or starts%1800:
                return jsonify(error="Choose a future half-hour boundary within one year."),400
            result=db.run("""INSERT INTO appointments(id,cid,starts,state)
                SELECT ?,id,?,'Open' FROM contractors WHERE id=? AND status='active'
                ON CONFLICT(cid,starts) DO UPDATE SET state='Open',lead_id=NULL
                WHERE appointments.state='Canceled'""",(uuid.uuid4().hex,starts,cid))
        elif data.get("action")=="confirm" and isinstance(data.get("id"),str):
            result=db.run("""UPDATE appointments SET state='Confirmed' WHERE cid=? AND id=?
                AND state='Requested' AND starts>? AND EXISTS(
                SELECT 1 FROM leads l JOIN lead_reservations r ON r.lead_id=l.id
                JOIN contractors c ON c.id=l.contractor_id
                WHERE l.id=appointments.lead_id AND c.id=appointments.cid AND r.contractor_id=c.id
                AND c.status='active' AND l.status='Qualified')""",(cid,data["id"],now))
        elif data.get("action")=="cancel" and isinstance(data.get("id"),str) and data.get("previous") in ("Open","Requested","Confirmed"):
            result=db.run("UPDATE appointments SET state='Canceled' WHERE cid=? AND id=? AND state=?",
                          (cid,data["id"],data["previous"]))
        else:
            return jsonify(error="Invalid appointment action."),400
        db.commit()
        if result.rowcount!=1:
            return jsonify(error="Check availability, qualification and contractor status."),409
        return jsonify(ok=True)
