"""Business schema and authenticated contractor API (USD amounts in integer cents)."""
import budget, secrets
import hmac, re, uuid, os
from urllib.parse import urlsplit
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
    migrate_contractor_config(db)
    budget.init(db)
    db.commit()

FIELDS = (
    'name', 'slug', 'license', 'tagline',
    'service_areas', 'services',
    'monthly_budget_cents', 'lead_price_cents',
    'status',
    'logo_url', 'primary_color', 'secondary_color',
    'contact_phone', 'contact_email',
    'website_url', 'notification_emails'
)

DEFAULTS = dict(
    license='',
    tagline='',
    service_areas='',
    services='',
    status='paused',
    logo_url='',
    primary_color='#0f2a4a',
    secondary_color='#c9962b',
    contact_phone='',
    contact_email='',
    website_url='',
    notification_emails=''
)
def validate_config(data):
    fields = (
        'logo_url', 'primary_color', 'secondary_color',
        'contact_phone', 'contact_email',
        'website_url', 'notification_emails'
    )

    for k in fields:
        if not isinstance(data[k], str) or len(data[k]) > 500:
            raise ValueError('Invalid ' + k)
        data[k] = data[k].strip()

    for k in ('primary_color', 'secondary_color'):
        if not re.fullmatch(r'#[0-9a-fA-F]{6}', data[k]):
            raise ValueError('Invalid ' + k)

    for k in ('logo_url', 'website_url'):
        if data[k]:
            url = urlsplit(data[k])
            if (
                url.scheme != 'https'
                or not url.hostname
                or url.username is not None
                or url.password is not None
                or any(c.isspace() for c in data[k])
            ):
                raise ValueError('Invalid ' + k)

    email_pattern = r'[^@\s,]+@[^@\s,]+\.[^@\s,]+'

    if data['contact_email']:
        if not re.fullmatch(email_pattern, data['contact_email']):
            raise ValueError('Invalid contact email')

    if data['notification_emails']:
        emails = [
            e.strip()
            for e in data['notification_emails'].split(',')
        ]

        if any(not re.fullmatch(email_pattern, e) for e in emails):
            raise ValueError('Invalid notification email')

        data['notification_emails'] = ', '.join(
            dict.fromkeys(emails)
        )

    if data['contact_phone']:
        if not re.fullmatch(
            r'[0-9+().\-\s]{7,30}',
            data['contact_phone']
        ):
            raise ValueError('Invalid contact phone')
def validate_required_fields(data):
    required_fields = {
        'name': 'Company name',
        'slug': 'Landing page slug',
        'license': 'Contractor license',
        'contact_email': 'Business email',
        'contact_phone': 'Business phone',
        'website_url': 'Company website',
        'services': 'Roofing services',
        'service_areas': 'ZIP codes',
        'notification_emails': 'Notification emails',
    }

    for field, label in required_fields.items():
        value = data.get(field)

        if not isinstance(value, str) or not value.strip():
            raise ValueError(label + ' is required')

    for field, label in (
        ('monthly_budget_cents', 'Monthly budget'),
        ('lead_price_cents', 'Cost per lead'),
    ):
        if field not in data or data[field] is None:
            raise ValueError(label + ' is required')

    zip_codes = [
        z.strip()
        for z in data['service_areas'].split(',')
    ]

    if any(
        not re.fullmatch(r'[0-9]{5}', z)
        for z in zip_codes
    ):
        raise ValueError(
            'Enter valid 5-digit ZIP codes separated by commas'
        )

    data['service_areas'] = ', '.join(
        dict.fromkeys(zip_codes)
    )

    phone_digits = re.sub(
        r'[^0-9]', '', data['contact_phone']
    )

    if not 7 <= len(phone_digits) <= 15:
        raise ValueError('Invalid business phone number')

    if not any(
        service.strip()
        for service in data['services'].split(',')
    ):
        raise ValueError('Roofing services are required')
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
    validate_config(data)
    return data
def migrate_contractor_config(db):
    columns = {
        'logo_url': '',
        'primary_color': '#0f2a4a',
        'secondary_color': '#c9962b',
        'contact_phone': '',
        'contact_email': '',
        'website_url': '',
        'notification_emails': '',
    }

    if db.pg:
        rows = db.run("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema()
            AND table_name = 'contractors'
        """).fetchall()
        existing = {row['column_name'] for row in rows}
    else:
        rows = db.run(
            "PRAGMA table_info(contractors)"
        ).fetchall()
        existing = {row['name'] for row in rows}

    for name, default in columns.items():
        if name not in existing:
            db.run(
                f"ALTER TABLE contractors ADD COLUMN "
                f"{name} TEXT NOT NULL DEFAULT '{default}'"
            )
def register(app,d,current):
    budget.register(app,d)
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
        ref=body.pop('application_id',None) if cid is None and isinstance(body,dict) else None
        if ref is not None and (not isinstance(ref,str) or not re.fullmatch('[a-f0-9]{32}',ref)): return jsonify(error="Invalid application"),400
        if not isinstance(body,dict) or not body or set(body)-set(FIELDS): return jsonify(error='Invalid fields'),400
        if cid:
            old=db.run('SELECT * FROM contractors WHERE id=?',(cid,)).fetchone()
            if not old: return jsonify(error='Not found'),404
            data={k:old[k] for k in FIELDS}; data.update(body)
        else: data={**DEFAULTS,**body}
        try:
            validate(data)

            deactivation_only = (
                cid is not None
                and body == {'status': 'inactive'}
            )

            if not deactivation_only:
                validate_required_fields(data)

        except ValueError as e:
            return jsonify(error=str(e)), 400

        if db.run('SELECT id FROM contractors WHERE slug=? AND id<>?',(data['slug'],cid or '')).fetchone(): return jsonify(error='Slug already exists'),409
        new=cid is None; cid=cid or uuid.uuid4().hex
        prepaid=new and budget.enabled()
        if prepaid and budget.mode()!="sandbox" and not budget.credentials():
            return jsonify(error="Monthly billing configuration is incomplete."),503
        if prepaid:
            data["status"]="paused"
        if not new and budget.enrolled(db,cid):
            if data["contact_email"].strip().lower()!=old["contact_email"].strip().lower():
                return jsonify(error="The private billing link is tied to this email. Contact support to change ownership."),409
            if data["status"]=="active" and budget.blocked(db,cid):
                return jsonify(error="Verify the monthly Stripe budget first."),409
            if any(data[k]!=old[k] for k in ("monthly_budget_cents","lead_price_cents")):
                return jsonify(error="Budget is managed through Stripe. Pricing is locked."),409
        try:
            if ref:
                import applications
                if not applications.complete(db,ref,data,cid):
                    db.c.rollback()
                    return jsonify(error="Check approval and keep the verified email, notification address, license and website unchanged."),409
            if new: db.run('INSERT INTO contractors (id,'+','.join(FIELDS)+') VALUES ('+','.join('?' for _ in range(len(FIELDS)+1))+')',(cid,*(data[k] for k in FIELDS)))
            else: db.run('UPDATE contractors SET '+','.join(k+'=?' for k in FIELDS)+' WHERE id=?',(*(data[k] for k in FIELDS),cid))
            if prepaid:
                db.run("INSERT INTO budget_invites(cid,token) VALUES(?,?)",(cid,secrets.token_urlsafe(32)))
                if budget.mode()=="live":
                    db.run("INSERT INTO budget_live_accounts(cid) VALUES(?)",(cid,))
            if not new and (data["status"] != "active" or
                            old["contact_email"].strip().lower() != data["contact_email"].strip().lower()):
                db.run("DELETE FROM portal_credentials WHERE cid=?", (cid,))
                db.run("DELETE FROM portal_access WHERE cid=?", (cid,))
            db.commit()
        except Exception as e:
            db.c.rollback()
            if getattr(e,'sqlstate',None)=='23505' or getattr(e,'sqlite_errorname','')=='SQLITE_CONSTRAINT_UNIQUE': return jsonify(error='Slug already exists'),409
            raise
        if prepaid:
            budget.invite(db,cid)
        return jsonify(id=cid,**data),201 if new else 200

    @app.get('/api/dashboard')
    def business_dashboard():
        from datetime import datetime, timezone
        month=datetime.now(timezone.utc).strftime('%Y-%m')
        db=d(); rows=db.run('SELECT c.*, COALESCE((SELECT SUM(b.amount_cents) FROM billing_ledger b WHERE b.contractor_id=c.id AND b.month=?),0) AS spent_cents FROM contractors c ORDER BY c.name',(month,)).fetchall()
        from delivery import summary
        totals = summary(db, month)
        paid={r["contractor_id"]:int(r["paid"]) for r in db.run("""SELECT b.contractor_id,
              SUM(p.amount_cents) AS paid FROM stripe_receipts p JOIN lead_reservations b
              ON b.lead_id=p.lead_id WHERE b.month=? GROUP BY b.contractor_id""",(month,)).fetchall()}
        import jobber_auth
        alerts={a["cid"]:a["state"] for a in db.run("SELECT cid,state FROM budget_alerts WHERE period=?",(month,))}
        contractors = []
        for row in rows:
            used, count = totals.get(row["id"], (0,0))
            remaining = max(0, row["monthly_budget_cents"] - used)
            connection=None
            if db.pg and os.getenv("KHADIJA_JOBBER")=="1" and jobber_auth.target(row["id"]):
                connection="connected" if jobber_auth.connected(db,row["id"]) else "available"
            contractors.append(dict(row, budget_alert=alerts.get(row["id"]), jobber=connection, paid_cents=paid.get(row["id"],0), demo_used=used, demo_count=count,
                                    demo_remaining=remaining,
                                    demo_capacity=remaining // row["lead_price_cents"]))
        # Group by date of capture, regardless of when a later status edit happened.
        counts = db.run("""SELECT status, COUNT(*) AS n FROM leads
                           WHERE substr(created_at,1,7)=? GROUP BY status""",(month,)).fetchall()
        statuses = {row["status"]: row["n"] for row in counts}
        received = sum(statuses.values())
        converted = statuses.get("Converted",0)
        activity = dict(received=received, new=statuses.get("New",0),
                        qualified=statuses.get("Qualified",0), converted=converted,
                        conversion_pct=round(100*converted/received,1) if received else None)
        from growth import summary as traffic
        published = db.run('''SELECT COUNT(*) AS n FROM landing_pages p JOIN contractors c
            ON c.id=p.contractor_id WHERE p.status='published' AND c.status='active' ''').fetchone()['n']
        return jsonify(budget_mode=budget.mode(),traffic=traffic(db,month),published=published,month=month,contractors=contractors,activity=activity,lead_count=db.run('SELECT COUNT(*) AS n FROM leads').fetchone()['n'])
