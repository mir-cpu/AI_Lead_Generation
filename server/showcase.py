"""Versioned page settings and contractor-scoped, normalized project images."""
import base64
import io
import json
import uuid
from flask import request, jsonify, abort, Response
from PIL import Image, ImageOps

def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS project_images(
        id TEXT PRIMARY KEY, contractor TEXT NOT NULL REFERENCES contractors(id) ON DELETE CASCADE,
        jpeg TEXT NOT NULL)""")

def latest(db, cid):
    row = db.run("""SELECT v.content_json FROM landing_page_versions v
        JOIN landing_pages p ON p.id=v.landing_page_id
        WHERE p.contractor_id=? ORDER BY v.version DESC LIMIT 1""",(cid,)).fetchone()
    return json.loads(row["content_json"]).get("showcase",{}) if row else {}

def settings(db,cid,body):
    if "showcase" not in body:
        return latest(db,cid)
    raw = body["showcase"]
    if not isinstance(raw,dict) or raw.get("layout") not in ("classic","portfolio","editorial"):
        raise ValueError
    def field(obj,key,n):
        val = obj.get(key,"")
        if not isinstance(val,str) or len(val)>n or chr(0) in val:
            raise ValueError
        return val.strip()
    result = dict(layout=raw["layout"],title=field(raw,"title",90),about=field(raw,"about",500),
                  process=field(raw,"process",300),projects=[])
    items = raw.get("projects",[])
    if not isinstance(items,list) or len(items)>4:
        raise ValueError
    for item in items:
        if not isinstance(item,dict):
            raise ValueError
        key,caption = field(item,"id",32),field(item,"caption",110)
        if not caption or not db.run("SELECT id FROM project_images WHERE id=? AND contractor=?",(key,cid)).fetchone():
            raise ValueError
        result["projects"].append(dict(id=key,caption=caption))
    if result["layout"]=="portfolio" and not items:
        raise ValueError
    return result

def register(app,d,current):
    # These routes inherit the landing-page admin and CSRF checks.
    @app.get("/api/landing-pages/style/<cid>")
    def page_style(cid):
        return jsonify(latest(d(),cid))

    @app.post("/api/landing-pages/images/<cid>")
    def project_upload(cid):
        db=d()
        if not db.run("SELECT id FROM contractors WHERE id=?",(cid,)).fetchone():
            abort(404)
        request.max_content_length=5*1024*1024
        if request.mimetype not in ("image/jpeg","image/png","image/webp"):
            return jsonify(error="Choose a JPEG, PNG or WebP photo."),400
        data=request.get_data()
        try:
            with Image.open(io.BytesIO(data),formats=["JPEG","PNG","WEBP"]) as photo:
                if photo.width*photo.height>20000000 or getattr(photo,"is_animated",False):
                    raise ValueError
                photo.thumbnail((1280,960))
                clean=ImageOps.exif_transpose(photo).convert("RGB")
                clean.info.clear()
                out=io.BytesIO()
                clean.save(out,format="JPEG",quality=82,optimize=True)
        except (ValueError,OSError,SyntaxError,Image.DecompressionBombError):
            return jsonify(error="Choose a valid still photo up to 20 megapixels."),400
        key=uuid.uuid4().hex
        db.run("INSERT INTO project_images VALUES(?,?,?)",
               (key,cid,base64.b64encode(out.getvalue()).decode()))
        db.commit()
        return jsonify(id=key),201

    @app.get("/project-photo/<key>")
    def project_photo(key):
        db=d()
        row=db.run("SELECT contractor,jpeg FROM project_images WHERE id=?",(key,)).fetchone()
        if not row:
            abort(404)
        live=db.run("""SELECT v.content_json FROM landing_pages p
            JOIN contractors c ON c.id=p.contractor_id
            JOIN landing_page_versions v ON v.landing_page_id=p.id
            WHERE p.contractor_id=? AND p.status='published' AND c.status='active'
            AND v.is_published=1""",(row["contractor"],)).fetchone()
        if not (live and any(item["id"]==key for item in
                json.loads(live["content_json"]).get("showcase",{}).get("projects",[]))) and not current():
            abort(404)
        return Response(base64.b64decode(row["jpeg"]),mimetype="image/jpeg",
                        headers={"Cache-Control":"private, no-store"})

