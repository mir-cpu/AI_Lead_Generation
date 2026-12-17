"""One-time publication of the two approved marketplace listings."""
import json
import time
import uuid

HOST = "khadija-admin.onrender.com"
EVENT = "publish_abrc_moran_20261216"
COMMON = "94550, 94551, 94566, 94588"
PROFILES = (
    dict(name="A Better Roofing Company",slug="abrc",license="1148383",
         tagline="Roof repair and replacement in the East Bay and on the Peninsula",
         contact_phone="(925) 370-1158",contact_email="customerservice@betterroofingco.com",
         website_url="https://abetterroofingcompany.com/",
         service_areas=COMMON+", 94582, 94583, 94506, 94526, 94507, 94595, 94596, 94597, 94598, 94027, 94025",
         services="Roof Replacement, Roof Repair, Emergency Roof Repair & Leak Response, Commercial Roofing, Roof Inspection & Maintenance, Insurance Claims & Storm Damage",
         primary_color="#233344",secondary_color="#C99E58"),
    dict(name="Moran Roofing",slug="moran",license="382400",
         tagline="Fifth-generation, family-operated roofers in the Tri-Valley",
         contact_phone="(925) 454-9200",contact_email="moranroofer@gmail.com",
         website_url="https://moranroofing.com/",service_areas=COMMON+", 94568",
         services="Re-Roofing, Roof Repair, Gutters & Downspouts, Multi-Family/HOA, Commercial Roofing, Attic Insulation, Other",
         primary_color="#223F87",secondary_color="#AC6819"),
)

def company_id(slug):
    return uuid.uuid5(uuid.NAMESPACE_URL, "https://"+HOST+"/roofing/"+slug).hex

def demo_lead(db,lid):
    row=db.run("SELECT contractor_id FROM leads WHERE id=?",(lid,)).fetchone()
    return bool(row and row["contractor_id"] in {company_id(p["slug"]) for p in PROFILES})

def publish(db):
    from business import FIELDS, validate, validate_required_fields
    from landing_pages import generate_content, utc_now
    if db.pg:
        db.run("SELECT pg_advisory_xact_lock(hashtext(?))",(EVENT,))
    if db.run("SELECT 1 FROM audit WHERE event=?",(EVENT,)).fetchone():
        db.commit()
        return
    for profile in PROFILES:
        slug=profile["slug"]
        cid=company_id(slug)
        if db.run("""SELECT 1 FROM contractors WHERE id=? OR slug=? OR license=?
                     OR lower(name)=lower(?) OR lower(contact_email)=lower(?)""",
                  (cid,slug,profile["license"],profile["name"],profile["contact_email"])).fetchone():
            continue
        data=dict(profile,notification_emails=profile["contact_email"],status="active",
                  logo_url=f"https://{HOST}/static/roofers/{slug}.png",
                  monthly_budget_cents=50000,lead_price_cents=5000)
        validate(data)
        validate_required_fields(data)
        db.run("INSERT INTO contractors(id,"+",".join(FIELDS)+") VALUES(?,"+
               ",".join("?" for _ in FIELDS)+")",(cid,*(data[k] for k in FIELDS)))
        page=generate_content(data)
        page["hero"].update(
            headline="Roofing for homes and businesses in the Tri-Valley" if slug=="moran"
                     else "Roof repairs and replacements in the East Bay and beyond",
            subheadline="Request an estimate in Livermore, Pleasanton or Dublin. Tell us about your roof, gutters or attic insulation."
                        if slug=="moran" else
                        "Request an estimate for a leak, storm damage or a new roof. Serving Livermore, Pleasanton, San Ramon, Danville, Alamo, Walnut Creek, Atherton and Menlo Park.")
        now=utc_now()
        pid=uuid.uuid4().hex
        db.run("""INSERT INTO landing_pages(id,contractor_id,status,created_at,updated_at)
                  VALUES(?,?,'published',?,?)""",(pid,cid,now,now))
        db.run("""INSERT INTO landing_page_versions(id,landing_page_id,version,content_json,
                  schema_version,generation_method,is_published,created_at)
                  VALUES(?,?,1,?,2,'template',1,?)""",(uuid.uuid4().hex,pid,json.dumps(page),now))
    db.run("INSERT INTO audit VALUES(?,?,?,?)",(time.time(),"system",EVENT,"local"))
    db.commit()
