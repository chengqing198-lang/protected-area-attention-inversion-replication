import os, json, time, csv, requests

OUT_DIR = str(Path(__file__).resolve().parents[1])
os.makedirs(OUT_DIR, exist_ok=True)

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})
WD_URL = "https://query.wikidata.org/sparql"

def run_sparql(label, query):
    for attempt in range(4):
        t0 = time.time()
        try:
            r = s.get(WD_URL, params={"query": query, "format": "json"}, timeout=45)
            if r.status_code == 200:
                rows = r.json()["results"]["bindings"]
                print(f"[WD OK {time.time()-t0:.1f}s] {label}: {len(rows)} rows", flush=True)
                return rows
            print(f"[WD HTTP {r.status_code}] {label}, attempt {attempt+1}", flush=True)
            time.sleep(3.5 * (attempt + 1))
        except Exception as e:
            print(f"[WD ERR] {label}, attempt {attempt+1}: {e}", flush=True)
            time.sleep(3.5 * (attempt + 1))
    return []

def val(b, k):
    return b.get(k, {}).get("value", "")

def parse_coord(wkt_pt):
    # "Point(lon lat)"
    if not wkt_pt or "Point(" not in wkt_pt:
        return None, None
    inner = wkt_pt.split("Point(")[1].split(")")[0].strip()
    parts = inner.split()
    if len(parts) == 2:
        return float(parts[1]), float(parts[0])
    return None, None

def aggregate_bindings(rows, region_group):
    by_qid = {}
    for b in rows:
        uri = val(b, "item")
        if not uri:
            continue
        qid = uri.rsplit("/", 1)[-1]
        rec = by_qid.setdefault(qid, {
            "qid": qid,
            "region_group": region_group,
            "country_label": val(b, "countryLabel"),
            "label_en": val(b, "itemLabelEn"),
            "label_local": val(b, "itemLabelLocal"),
            "wdpa_id": "",
            "osm_relation_id": "",
            "iucn_cat": "",
            "area_km2": "",
            "inception_year": "",
            "lat": "",
            "lon": "",
            "is_whs": False,
            "is_5a": False,
            "instance_types": set(),
            "en_wiki": "",
            "zh_wiki": "",
        })
        if val(b, "wdpa") and not rec["wdpa_id"]:
            rec["wdpa_id"] = val(b, "wdpa")
        if val(b, "osm") and not rec["osm_relation_id"]:
            rec["osm_relation_id"] = val(b, "osm")
        if val(b, "iucnLabel") and not rec["iucn_cat"]:
            rec["iucn_cat"] = val(b, "iucnLabel")
        if val(b, "area") and not rec["area_km2"]:
            rec["area_km2"] = val(b, "area")
        if val(b, "inception") and not rec["inception_year"]:
            rec["inception_year"] = val(b, "inception")[:4]
        if val(b, "coord") and not rec["lat"]:
            lat, lon = parse_coord(val(b, "coord"))
            if lat is not None:
                rec["lat"] = lat
                rec["lon"] = lon
        if val(b, "whs"):
            rec["is_whs"] = True
        if val(b, "fiveA"):
            rec["is_5a"] = True
        if val(b, "typeLabel"):
            rec["instance_types"].add(val(b, "typeLabel"))
        if val(b, "enWiki") and not rec["en_wiki"]:
            rec["en_wiki"] = val(b, "enWiki").split("/wiki/")[-1]
        if val(b, "zhWiki") and not rec["zh_wiki"]:
            rec["zh_wiki"] = val(b, "zhWiki").split("/wiki/")[-1]
    out = []
    for rec in by_qid.values():
        rec["instance_types"] = "; ".join(sorted(rec["instance_types"]))
        out.append(rec)
    return out

COMMON_OPT = """
  OPTIONAL { ?item wdt:P809 ?wdpa . }
  OPTIONAL { ?item wdt:P402 ?osm . }
  OPTIONAL { ?item wdt:P814 ?iucn . ?iucn rdfs:label ?iucnLabel . FILTER(LANG(?iucnLabel)="en") }
  OPTIONAL { ?item wdt:P2046 ?area . }
  OPTIONAL { ?item wdt:P571 ?inception . }
  OPTIONAL { ?item wdt:P625 ?coord . }
  OPTIONAL { ?item wdt:P1435 ?whs . VALUES ?whs { wd:Q9259 wd:Q43113623 wd:Q16617071 } }
  OPTIONAL { ?item wdt:P1435 ?fiveA . VALUES ?fiveA { wd:Q10421521 wd:Q15978655 } }
  OPTIONAL { ?enWiki schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }
  OPTIONAL { ?zhWiki schema:about ?item ; schema:isPartOf <https://zh.wikipedia.org/> . }
  OPTIONAL { ?item rdfs:label ?itemLabelEn . FILTER(LANG(?itemLabelEn)="en") }
  OPTIONAL { ?item rdfs:label ?itemLabelLocal . FILTER(LANG(?itemLabelLocal)="zh") }
  OPTIONAL { ?item wdt:P17 ?country . ?country rdfs:label ?countryLabel . FILTER(LANG(?countryLabel)="en") }
"""

all_records = []

# 1. US National Parks (Q34918903)
q_us_np = """
SELECT ?item ?itemLabelEn ?itemLabelLocal ?countryLabel ?wdpa ?osm ?iucnLabel ?area ?inception ?coord ?whs ?fiveA ?typeLabel ?enWiki ?zhWiki WHERE {
  ?item wdt:P31 wd:Q34918903 .
  BIND("US National Park" AS ?typeLabel)
""" + COMMON_OPT + "}"
all_records.extend(aggregate_bindings(run_sparql("US National Parks", q_us_np), "North_America_US"))
time.sleep(2.5)

# 2. US National Monuments & Wildlife Refuges with OSM P402 (subset with polygons & enWiki)
q_us_extra = """
SELECT ?item ?itemLabelEn ?itemLabelLocal ?countryLabel ?wdpa ?osm ?iucnLabel ?area ?inception ?coord ?whs ?fiveA ?typeLabel ?enWiki ?zhWiki WHERE {
  VALUES ?ptype { wd:Q2910099 wd:Q893775 wd:Q3311739 }
  ?item wdt:P31 ?ptype ; wdt:P17 wd:Q30 ; wdt:P402 ?osm .
  ?enWiki schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> .
  ?ptype rdfs:label ?typeLabel . FILTER(LANG(?typeLabel)="en")
""" + COMMON_OPT.replace("OPTIONAL { ?item wdt:P402 ?osm . }", "").replace("OPTIONAL { ?enWiki schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }", "") + "} LIMIT 300"
all_records.extend(aggregate_bindings(run_sparql("US NWR/Monuments/Wilderness (with OSM)", q_us_extra), "North_America_US_Other"))
time.sleep(2.5)

# 3. Canada National Parks (Q3561341)
q_ca = """
SELECT ?item ?itemLabelEn ?itemLabelLocal ?countryLabel ?wdpa ?osm ?iucnLabel ?area ?inception ?coord ?whs ?fiveA ?typeLabel ?enWiki ?zhWiki WHERE {
  ?item wdt:P31 wd:Q3561341 .
  BIND("Canada National Park" AS ?typeLabel)
""" + COMMON_OPT + "}"
all_records.extend(aggregate_bindings(run_sparql("Canada National Parks", q_ca), "North_America_Canada"))
time.sleep(2.5)

# 4. Europe National Parks (Q46169 directly in 16 European countries, with OSM P402 or WDPA P809)
q_eu = """
SELECT ?item ?itemLabelEn ?itemLabelLocal ?countryLabel ?wdpa ?osm ?iucnLabel ?area ?inception ?coord ?whs ?fiveA ?typeLabel ?enWiki ?zhWiki WHERE {
  VALUES ?country { wd:Q145 wd:Q183 wd:Q142 wd:Q29 wd:Q38 wd:Q39 wd:Q20 wd:Q34 wd:Q36 wd:Q40 wd:Q33 wd:Q41 wd:Q45 wd:Q224 wd:Q218 wd:Q213 }
  ?item wdt:P17 ?country ; wdt:P31 wd:Q46169 ; wdt:P402 ?osm .
  BIND("Europe National Park" AS ?typeLabel)
""" + COMMON_OPT.replace("OPTIONAL { ?item wdt:P402 ?osm . }", "").replace("OPTIONAL { ?item wdt:P17 ?country . ?country rdfs:label ?countryLabel . FILTER(LANG(?countryLabel)=\"en\") }", "?country rdfs:label ?countryLabel . FILTER(LANG(?countryLabel)=\"en\")") + "}"
all_records.extend(aggregate_bindings(run_sparql("Europe National Parks (with OSM)", q_eu), "Europe"))
time.sleep(2.5)

# 5. China Protected Areas directly on Wikidata (National Nature Reserves, National Parks, Biosphere Reserves, National Geoparks, National Forest Parks, Scenic Areas)
q_cn = """
SELECT ?item ?itemLabelEn ?itemLabelLocal ?countryLabel ?wdpa ?osm ?iucnLabel ?area ?inception ?coord ?whs ?fiveA ?typeLabel ?enWiki ?zhWiki WHERE {
  VALUES ?ptype { wd:Q11085513 wd:Q108857350 wd:Q46169 wd:Q179049 wd:Q158454 wd:Q10873440 wd:Q11085509 wd:Q10912202 }
  ?item wdt:P17 wd:Q148 ; wdt:P31 ?ptype .
  ?ptype rdfs:label ?typeLabel . FILTER(LANG(?typeLabel)="en")
""" + COMMON_OPT + "}"
all_records.extend(aggregate_bindings(run_sparql("China Protected Areas (Direct P31)", q_cn), "China"))
time.sleep(2.5)

# 6. China 5A Tourist Attractions & National Parks/Scenic Areas (Q10421521 / Q15978655) with coordinates
q_cn_5a = """
SELECT ?item ?itemLabelEn ?itemLabelLocal ?countryLabel ?wdpa ?osm ?iucnLabel ?area ?inception ?coord ?whs ?fiveA ?typeLabel ?enWiki ?zhWiki WHERE {
  ?item wdt:P17 wd:Q148 ; wdt:P1435 wd:Q10421521 ; wdt:P625 ?coord .
  BIND("China 5A Scenic Area" AS ?typeLabel)
  BIND(wd:Q10421521 AS ?fiveA)
""" + COMMON_OPT.replace("OPTIONAL { ?item wdt:P625 ?coord . }", "").replace("OPTIONAL { ?item wdt:P1435 ?fiveA . VALUES ?fiveA { wd:Q10421521 wd:Q15978655 } }", "") + "}"
all_records.extend(aggregate_bindings(run_sparql("China 5A Scenic Areas", q_cn_5a), "China_5A"))

# Deduplicate by QID (preserving primary region_group order: US/Canada/EU/China over China_5A)
dedup = {}
for rec in all_records:
    q = rec["qid"]
    if q not in dedup:
        dedup[q] = rec
    else:
        if rec["is_5a"]:
            dedup[q]["is_5a"] = True
        if rec["is_whs"]:
            dedup[q]["is_whs"] = True
        if rec["osm_relation_id"] and not dedup[q]["osm_relation_id"]:
            dedup[q]["osm_relation_id"] = rec["osm_relation_id"]
        if rec["wdpa_id"] and not dedup[q]["wdpa_id"]:
            dedup[q]["wdpa_id"] = rec["wdpa_id"]
        if rec["instance_types"] and rec["instance_types"] not in dedup[q]["instance_types"]:
            dedup[q]["instance_types"] = dedup[q]["instance_types"] + "; " + rec["instance_types"]

rows_out = list(dedup.values())
by_reg = {}
for r in rows_out:
    by_reg[r["region_group"]] = by_reg.get(r["region_group"], 0) + 1
print("\n=== DEDUPLICATED WIKIDATA MASTER CATALOG COUNTS ===", flush=True)
for k, v in sorted(by_reg.items()):
    osm_n = sum(1 for r in rows_out if r["region_group"] == k and r["osm_relation_id"])
    wdpa_n = sum(1 for r in rows_out if r["region_group"] == k and r["wdpa_id"])
    print(f"  {k:24s}: total={v:4d} | with_OSM_P402={osm_n:3d} | with_WDPA_P809={wdpa_n:3d}", flush=True)

csv_p = os.path.join(OUT_DIR, "wikidata_cross_continental_pa_raw.csv")
with open(csv_p, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows_out[0].keys()))
    w.writeheader()
    w.writerows(rows_out)
print(f"Saved {len(rows_out)} unique QIDs -> {csv_p}", flush=True)
