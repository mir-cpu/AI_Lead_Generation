"""Generate unpublished drafts only for enrolled contractors with review findings."""
import json
import os
import uuid
from datetime import datetime, timezone
import ai_copy


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS draft_runs(
        cid TEXT NOT NULL REFERENCES contractors(id) ON DELETE CASCADE,
        month TEXT NOT NULL, version_id TEXT NOT NULL, PRIMARY KEY(cid,month))""")
    db.commit()


def draft(db,cid,findings):
    from landing_pages import generate_content,utc_now
    if not cid or cid not in os.getenv("KHADIJA_AUTO_DRAFT_IDS","").split(","):
        return False
    if not {"SEO","Content","Conversion"}.intersection(findings):
        return False
    month=datetime.now(timezone.utc).strftime("%Y-%m")
    snapshot=db.run("SELECT * FROM contractors WHERE id=? AND status='active'",(cid,)).fetchone()
    page=db.run("""SELECT p.id,v.version,v.content_json FROM landing_pages p
        JOIN landing_page_versions v ON v.landing_page_id=p.id AND v.is_published=1
        WHERE p.contractor_id=? AND p.status='published'
        AND NOT EXISTS(SELECT 1 FROM landing_page_versions n WHERE n.landing_page_id=p.id AND n.version>v.version)
        AND NOT EXISTS(SELECT 1 FROM draft_runs r WHERE r.cid=p.contractor_id AND r.month=?)""",(cid,month)).fetchone()
    db.commit()
    if not snapshot or not page:
        return False
    content=generate_content(snapshot)
    meta=ai_copy.generate(content,"local_ai","friendly")
    if meta["method"]!="local_ai":
        return False
    old=json.loads(page["content_json"])
    if all(content.get(k)==old.get(k) for k in ("hero","seo","services","service_areas","faq")):
        return False
    meta["review_topics"]=sorted(findings)
    if not db.pg:
        db.run("BEGIN IMMEDIATE")
    try:
        current=db.run("SELECT * FROM contractors WHERE id=?"+(" FOR SHARE" if db.pg else ""),(cid,)).fetchone()
        if not current or dict(current)!=dict(snapshot):
            db.c.rollback()
            return False
        live=db.run("SELECT status FROM landing_pages WHERE id=?"+(" FOR UPDATE" if db.pg else ""),
                    (page["id"],)).fetchone()
        latest=db.run("""SELECT version,is_published FROM landing_page_versions
            WHERE landing_page_id=? ORDER BY version DESC LIMIT 1""",(page["id"],)).fetchone()
        if not live or live["status"]!="published" or not latest or not latest["is_published"] or latest["version"]!=page["version"]:
            db.c.rollback()
            return False
        vid=uuid.uuid4().hex
        if not db.run("INSERT INTO draft_runs VALUES(?,?,?) ON CONFLICT(cid,month) DO NOTHING",
                      (cid,month,vid)).rowcount:
            db.c.rollback()
            return False
        now=utc_now()
        db.run("""INSERT INTO landing_page_versions(id,landing_page_id,version,content_json,
            schema_version,generation_method,is_published,created_at) VALUES(?,?,?,?,2,'local_ai',0,?)""",
            (vid,page["id"],latest["version"]+1,json.dumps(content),now))
        db.run("UPDATE landing_pages SET updated_at=? WHERE id=?",(now,page["id"]))
        db.commit()
        return True
    except Exception:
        db.c.rollback()
        raise
