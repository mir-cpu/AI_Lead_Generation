"""Generate reviewable additions to existing guides without sending lead data off site."""
import hashlib
import json

TOPICS = {
    "roof-repair": ("What if the same leak returns after a repair?",
        "Include the date and location of the earlier repair. Ask whether the new estimate includes tracing the source, and how the roofer handles a return visit if the same spot leaks again."),
    "roof-replacement": ("How can I compare two different roof replacement prices?",
        "Ask both bidders to use the same roof area and list material names, removal and disposal separately. Request the unit price for replacing damaged decking so you can compare possible extra charges."),
    "urgent-repairs": ("Does sending an urgent request guarantee a visit?",
        "No. Confirm a response time directly with the contractor. Ask for the price of temporary work and whether any of it will count toward the final repair."),
    "commercial-roofing": ("Can my business stay open during the work?",
        "Request a phased schedule showing which entrances and parking spaces the crew expects to use. Ask how deliveries, noise and weather delays could affect your operating hours."),
    "inspection": ("What should I ask for after a roof inspection?",
        "Ask for a short list of findings with dates, locations and photographs. Have the roofer distinguish recommended maintenance from work included in the quoted price."),
    "gutters": ("Can I request an estimate for one section of gutter?",
        "Identify the affected side of the building and the nearest downspout. Ask the company to price work on that section separately from any proposed replacement of the full run."),
    "attic-insulation": ("How do I compare insulation estimates?",
        "Ask each company to state the area included, the product name and whether preparation and removal are separate charges. Request the same breakdown for every proposal."),
    "storm-damage": ("What if temporary storm repairs are already complete?",
        "Share the dates, invoices and photos you already have. Ask for a separate scope for remaining work so temporary repairs do not appear twice in your comparison."),
    "multi-family": ("How should a proposal cover multiple buildings?",
        "Ask for a line item for each building and a separate total for shared work. Request a resident notice schedule and one point of contact for changes."),
    "re-roofing": ("What if two roofers recommend different scopes?",
        "Ask each roofer to describe what will be removed, which existing materials would remain, and what would trigger a revision. Compare written exclusions before comparing the totals.")
}


def init(db):
    db.run("""CREATE TABLE IF NOT EXISTS guide_approvals(
        slug TEXT PRIMARY KEY, revision TEXT NOT NULL, reviewer TEXT NOT NULL, reviewed_at TEXT NOT NULL)""")


def generate(db,pages):
    approved = {r["slug"]:r["revision"] for r in db.run("SELECT slug,revision FROM guide_approvals")}
    for slug,page in pages.items():
        if slug not in TOPICS:
            continue
        question,answer = TOPICS[slug]
        areas = page["areas"]
        shared = [z for z in areas if sum(z in c["areas"] for c in page["rows"])>1]
        if shared:
            sample = ", ".join(shared[:3])
            local = f"For {page['service'].lower()} in {sample}, you can compare multiple companies. Choose your property ZIP below to see which ones serve it."
        else:
            local = f"Looking for {page['service'].lower()} in {areas[0]}? Choose that ZIP below to review the listing and confirm availability directly."
        faq = dict(question=question,answer=answer,local=local)
        revision = hashlib.sha256(json.dumps([faq,areas],sort_keys=True).encode()).hexdigest()
        page["faq"] = dict(**faq,revision=revision,live=approved.get(slug)==revision)


def queue(pages,metrics):
    stats = {row["service"]:row for row in metrics}
    drafts = []
    for slug,page in pages.items():
        if "faq" not in page:
            continue
        row = stats.get(page["service"],{})
        drafts.append(dict(**page["faq"],slug=slug,service=page["service"],
                           views=row.get("views",0),requests=row.get("requests",0),
                           coverage=len(page["areas"])))
    return sorted(drafts,key=lambda x:(x["live"], -max(0,x["views"]-x["requests"]),
                                       -x["coverage"],x["slug"]))


def review(db,pages,slug,revision,user,now,publish):
    item = pages.get(slug,{}).get("faq")
    if not item or item["revision"]!=revision:
        return False
    if publish:
        db.run("""INSERT INTO guide_approvals(slug,revision,reviewer,reviewed_at)
                  VALUES(?,?,?,?) ON CONFLICT(slug) DO UPDATE SET revision=excluded.revision,
                  reviewer=excluded.reviewer,reviewed_at=excluded.reviewed_at""",
               (slug,revision,user,now))
    else:
        db.run("DELETE FROM guide_approvals WHERE slug=? AND revision=?",(slug,revision))
    return True

