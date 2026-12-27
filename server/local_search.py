"""Public service areas derived only from currently published coverage."""
from flask import abort, render_template
import acquisition

CITIES = {
    "livermore": ("Livermore", ("94550","94551"),
        "https://www.livermoreca.gov/departments/community-development/permit-center",
        "Livermore Permit Center",
        "For a reroof estimate, ask the roofer to separate removal, deck repairs and new materials. Confirm who will check the property jurisdiction and arrange inspections."),
    "pleasanton": ("Pleasanton", ("94566","94588"),
        "https://www.cityofpleasantonca.gov/our-government/community-and-economic-development/permits-forms-fees/",
        "Pleasanton permits, forms and fees",
        "If the roof has solar panels or shared sections, ask who coordinates access, removal and reinstallation. Compare those charges separately from roofing materials and ask about permit fees."),
    "dublin": ("Dublin", ("94568",),
        "https://dublin.ca.gov/586/Building-Permits","City of Dublin building permits",
        "Before changing the roof material, ask for product details and a written explanation of any changes to the roof structure. Check the city’s application instructions before agreeing on a start date."),
    "san-ramon": ("San Ramon", ("94582","94583"),
        "https://www.sanramon.ca.gov/our_city/departments_and_divisions/community_development/building_and_safety_services",
        "San Ramon Building and Safety",
        "For a reroof, agree on who will submit the application, confirm the permit type with the city and keep the permit reference with the bid.")
}


# Coverage is determined by the published inventory, never by this label map.
BAY_AREAS = {
    "Livermore": ("94550","94551"), "Pleasanton": ("94566","94588"),
    "Dublin": ("94568",), "Danville": ("94506","94526"), "Alamo": ("94507",),
    "San Ramon": ("94582","94583"), "Walnut Creek": ("94595","94596","94597","94598"),
    "Menlo Park": ("94025",), "Atherton": ("94027",)
}


def markets(db):
    index = {}
    for c in acquisition.inventory(db):
        for area in sorted(c["areas"]):
            index.setdefault(area,[]).append(dict(slug=c["slug"],name=c["company"]["name"],
                                                  services=c["services"],version=c["vid"]))
    cities = {}
    for slug,(name,zips,url,label,tip) in CITIES.items():
        covered = {z:index[z] for z in zips if z in index}
        if covered:
            cities[slug] = dict(name=name,zips=covered,url=url,label=label,tip=tip)
    return dict(cities=cities,areas=dict(sorted(index.items())))


def paths(data):
    if not data["areas"]:
        return {}
    return {"/areas/":data,**{"/areas/"+s:v for s,v in data["cities"].items()}}


def register(app,d):
    import organic

    @app.get("/areas/")
    @app.get("/areas/<slug>")
    def area_directory(slug=None):
        data = markets(d())
        city = data["cities"].get(slug)
        if not data["areas"] or (slug and not city):
            abort(404)
        areas = city["zips"] if city else data["areas"]
        services = {z:sorted({s for c in rows for s in c["services"]}) for z,rows in areas.items()}
        regions = {name:[z for z in zips if z in areas] for name,zips in BAY_AREAS.items()
                   if not city and any(z in areas for z in zips)}
        return render_template("areas.html",regions=regions,city=city,cities=data["cities"],areas=areas,
                               service_rows={z:[dict(services=r["services"]) for r in rows] for z,rows in areas.items()},
                               services=services,canonical=organic.origin()+"/areas/"+(slug or ""),
                               guides={v[0]:k for k,v in organic.GUIDES.items()})
