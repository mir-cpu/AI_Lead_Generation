"""Business schema and authenticated contractor API (USD amounts in integer cents)."""
import hmac, re, uuid
from flask import jsonify, request

def init_business(db):
    for sql in (
        '''CREATE TABLE IF NOT EXISTS contractors (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
        license TEXT NOT NULL DEFAULT '', tagline TEXT NOT NULL DEFAULT '',
        service_areas TEXT NOT NULL DEFAULT '', services TEXT NOT NULL DEFAULT '',
        monthly_budget_cents INTEGER NOT NULL CHECK(monthly_budget_cents >= 0),
        lead_price_cents INTEGER NOT NULL CHECK(lead_price_cents > 0),
        status TEXT NOT NULL CHECK(status IN ('active','paused','inactive')))''',
        '''CREATE TABLE IF NOT EXISTS leads (
        id TEXT PRIMARY KEY, contractor_id TEXT REFERENCES contractors(id),
        customer_name TEXT NOT NULL, city TEXT NOT NULL, service TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'New', created_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS monthly_budgets (
        contractor_id TEXT NOT NULL REFERENCES contractors(id), month TEXT NOT NULL,
        limit_cents INTEGER NOT NULL CHECK(limit_cents >= 0), PRIMARY KEY(contractor_id,month))''',
        '''CREATE TABLE IF NOT EXISTS billing_ledger (
        id TEXT PRIMARY KEY, contractor_id TEXT NOT NULL REFERENCES contractors(id),
        lead_id TEXT NOT NULL UNIQUE REFERENCES leads(id), month TEXT NOT NULL,
        amount_cents INTEGER NOT NULL CHECK(amount_cents >= 0))'''):
        db.run(sql)
    db.commit()

FIELDS = ('name','slug','license','tagline','service_areas','services','monthly_budget_cents','lead_price_cents','status')
DEFAULTS = dict(license='', tagline='', service_areas='', services='', status='paused')

def validate(data):
    if set(data) != set(FIELDS): raise ValueError('Missing or unknown contractor fields')
    for k in FIELDS[:6]:
        if not isinstance(data[k],str) or len(data[k]) > 500: raise ValueError('Invalid '+k)
        data[k] = data[k].strip()
    if not data['name'] or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',data['slug']) or len(data['slug'])>80: raise ValueError('Invalid name or slug')
    for k in FIELDS[6:8]:
        if type(data[k]) is not int or not 0 <= data[k] <= 100000000: raise ValueError('Invalid '+k)
    if not data['lead_price_cents']: raise ValueError('Lead price must be positive')
    if data['status'] not in ('active','paused','inactive'): raise ValueError('Invalid status')
    return data

def register(app,d,current):
    @app.before_request
    def protect_business():
        if request.path.startswith('/api/contractors') or request.path == '/api/dashboard':
            s=current()
            if not s: return jsonify(error='unauthenticated'),401
            if request.method not in ('GET','HEAD','OPTIONS') and not hmac.compare_digest(request.headers.get('X-CSRF-Token',''),s['csrf']): return jsonify(error='Forbidden'),403

    @app.get('/api/contractors')
    def contractors():
        return jsonify([dict(r) for r in d().run('SELECT * FROM contractors ORDER BY name,id').fetchall()])

    @app.get('/api/contractors/<cid>')
    def contractor(cid):
        row=d().run('SELECT * FROM contractors WHERE id=?',(cid,)).fetchone()
        return jsonify(dict(row)) if row else (jsonify(error='Not found'),404)

    @app.post('/api/contractors')
    @app.patch('/api/contractors/<cid>')
    def save_contractor(cid=None):
        db=d(); body=request.get_json(silent=True)
        if not isinstance(body,dict) or not body or set(body)-set(FIELDS): return jsonify(error='Invalid fields'),400
        if cid:
            old=db.run('SELECT * FROM contractors WHERE id=?',(cid,)).fetchone()
            if not old: return jsonify(error='Not found'),404
            data={k:old[k] for k in FIELDS}; data.update(body)
        else: data={**DEFAULTS,**body}
        try: validate(data)
        except ValueError as e: return jsonify(error=str(e)),400
        if db.run('SELECT id FROM contractors WHERE slug=? AND id<>?',(data['slug'],cid or '')).fetchone(): return jsonify(error='Slug already exists'),409
        new=cid is None; cid=cid or uuid.uuid4().hex
        try:
            if new: db.run('INSERT INTO contractors (id,'+','.join(FIELDS)+') VALUES ('+','.join('?' for _ in range(len(FIELDS)+1))+')',(cid,*(data[k] for k in FIELDS)))
            else: db.run('UPDATE contractors SET '+','.join(k+'=?' for k in FIELDS)+' WHERE id=?',(*(data[k] for k in FIELDS),cid))
            db.commit()
        except Exception as e:
            db.c.rollback()
            if getattr(e,'sqlstate',None)=='23505' or getattr(e,'sqlite_errorname','')=='SQLITE_CONSTRAINT_UNIQUE': return jsonify(error='Slug already exists'),409
            raise
        return jsonify(id=cid,**data),201 if new else 200

    @app.get('/api/dashboard')
    def business_dashboard():
        from datetime import datetime, timezone
        month=datetime.now(timezone.utc).strftime('%Y-%m')
        db=d(); rows=db.run('SELECT c.*, COALESCE((SELECT SUM(b.amount_cents) FROM billing_ledger b WHERE b.contractor_id=c.id AND b.month=?),0) AS spent_cents FROM contractors c ORDER BY c.name',(month,)).fetchall()
        return jsonify(month=month,contractors=[dict(r) for r in rows],lead_count=db.run('SELECT COUNT(*) AS n FROM leads').fetchone()['n'])
