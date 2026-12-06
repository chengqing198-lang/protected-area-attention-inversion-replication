import requests, json, time

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})

WD_URL = "https://query.wikidata.org/sparql"

def wd_count(label, sparql):
    t0 = time.time()
    try:
        r = s.get(WD_URL, params={"query": sparql, "format": "json"}, timeout=35)
        if r.status_code == 200:
            b = r.json()["results"]["bindings"]
            print(f"[WD OK {time.time()-t0:.1f}s] {label}: {b[0] if b else 'empty'}", flush=True)
        else:
            print(f"[WD HTTP {r.status_code}] {label}", flush=True)
    except Exception as e:
        print(f"[WD ERR] {label}: {e}", flush=True)

print("=== 1. Probing Wikidata Protected Area Counts (China / US / Canada / Europe) ===", flush=True)
wd_count("China PAs (P809 WDPA or national nature reserve/NP)", """
SELECT (COUNT(DISTINCT ?item) AS ?total) (COUNT(DISTINCT ?osm) AS ?with_osm) (COUNT(DISTINCT ?wdpa) AS ?with_wdpa) WHERE {
  ?item wdt:P17 wd:Q148 .
  { ?item wdt:P31/wdt:P279* wd:Q473972 . }
  UNION { ?item wdt:P809 ?wdpa0 . }
  OPTIONAL { ?item wdt:P402 ?osm . }
  OPTIONAL { ?item wdt:P809 ?wdpa . }
  FILTER EXISTS { ?sitelink schema:about ?item ; schema:isPartOf <https://zh.wikipedia.org/> . }
}
""")

wd_count("US National Parks (Q34918903)", """
SELECT (COUNT(DISTINCT ?item) AS ?total) (COUNT(DISTINCT ?osm) AS ?with_osm) (COUNT(DISTINCT ?wdpa) AS ?with_wdpa) WHERE {
  ?item wdt:P31 wd:Q34918903 .
  OPTIONAL { ?item wdt:P402 ?osm . }
  OPTIONAL { ?item wdt:P809 ?wdpa . }
}
""")

wd_count("Canada National Parks (Q3561341)", """
SELECT (COUNT(DISTINCT ?item) AS ?total) (COUNT(DISTINCT ?osm) AS ?with_osm) (COUNT(DISTINCT ?wdpa) AS ?with_wdpa) WHERE {
  ?item wdt:P31/wdt:P279* wd:Q3561341 .
  OPTIONAL { ?item wdt:P402 ?osm . }
  OPTIONAL { ?item wdt:P809 ?wdpa . }
}
""")

wd_count("Europe National Parks (Q46169 in 14 EU/EEA countries)", """
SELECT (COUNT(DISTINCT ?item) AS ?total) (COUNT(DISTINCT ?osm) AS ?with_osm) (COUNT(DISTINCT ?wdpa) AS ?with_wdpa) WHERE {
  VALUES ?country { wd:Q145 wd:Q183 wd:Q142 wd:Q29 wd:Q38 wd:Q39 wd:Q20 wd:Q34 wd:Q36 wd:Q40 wd:Q33 wd:Q41 wd:Q45 wd:Q224 }
  ?item wdt:P17 ?country ; wdt:P31/wdt:P279* wd:Q46169 .
  OPTIONAL { ?item wdt:P402 ?osm . }
  OPTIONAL { ?item wdt:P809 ?wdpa . }
  FILTER EXISTS { ?sitelink schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }
}
""")

print("\n=== 2. Probing Exact Polygon & GBIF Geometry Endpoints ===", flush=True)
# Test US NPS official ArcGIS FeatureServer
try:
    r = s.get(
        "https://services1.arcgis.com/fBc8EJBxQRMcHlei/arcgis/rest/services/NPS_Land_Resources_Division_Boundary_and_Tract_Data_Service/FeatureServer/2/query",
        params={"where": "UNIT_TYPE='National Park'", "returnCountOnly": "true", "f": "json"},
        timeout=15
    )
    print("US NPS ArcGIS FeatureServer:", r.status_code, r.text[:200], flush=True)
except Exception as e:
    print("US NPS err:", e, flush=True)

# Test polygons.openstreetmap.fr (Yellowstone relation 1453306)
try:
    r = s.get("https://polygons.openstreetmap.fr/get_geojson.py", params={"id": 1453306, "params": "0.005000-0.001000-0.001000"}, timeout=15)
    print("OSM polygons.fr (Yellowstone):", r.status_code, len(r.text), r.text[:120], flush=True)
except Exception as e:
    print("OSM polygons.fr err:", e, flush=True)

# Test GBIF exact WKT polygon query (counter-clockwise rectangle over Xishuangbanna XTBG)
wkt = "POLYGON((101.18 21.88, 101.34 21.88, 101.34 21.98, 101.18 21.98, 101.18 21.88))"
try:
    r_h = s.get("https://api.gbif.org/v1/occurrence/search", params={"geometry": wkt, "basisOfRecord": "HUMAN_OBSERVATION", "limit": 0}, timeout=15)
    r_p = s.get("https://api.gbif.org/v1/occurrence/search", params={"geometry": wkt, "basisOfRecord": "PRESERVED_SPECIMEN", "limit": 0}, timeout=15)
    print("GBIF WKT polygon test: HUMAN_OBS=", r_h.json().get("count"), "PRESERVED_SPECIMEN=", r_p.json().get("count"), flush=True)
except Exception as e:
    print("GBIF WKT err:", e, flush=True)

# Test WorldClim 2.1 elevation / bioclim direct zip header
for name, url in [
    ("WorldClim_elev_2.5m", "https://geodata.ucdavis.edu/climate/worldclim/2_1/base/wc2.1_2.5m_elev.zip"),
    ("WorldClim_bio_2.5m", "https://geodata.ucdavis.edu/climate/worldclim/2_1/base/wc2.1_2.5m_bio.zip"),
    ("BiodiversityMapping_Richness", "https://biodiversitymapping.org/wp-content/uploads/2020/02/Richness_2019.zip"),
]:
    try:
        r = s.head(url, allow_redirects=True, timeout=12)
        print(f"HEAD {name}: HTTP {r.status_code}, size={r.headers.get('Content-Length')}", flush=True)
    except Exception as e:
        print(f"HEAD {name} ERR:", e, flush=True)
