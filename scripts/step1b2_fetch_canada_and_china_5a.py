import os, time, csv, requests

OUT_DIR = str(Path(__file__).resolve().parents[1])
s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})
WD_URL = "https://query.wikidata.org/sparql"

def run_sparql(label, query):
    for attempt in range(3):
        try:
            r = s.get(WD_URL, params={"query": query, "format": "json"}, timeout=40)
            if r.status_code == 200:
                rows = r.json()["results"]["bindings"]
                print(f"[WD OK] {label}: {len(rows)} rows", flush=True)
                return rows
            print(f"[WD HTTP {r.status_code}] {label}", flush=True)
            time.sleep(3 * (attempt + 1))
        except Exception as e:
            print(f"[WD ERR] {label}: {e}", flush=True)
            time.sleep(3 * (attempt + 1))
    return []

def val(b, k):
    return b.get(k, {}).get("value", "")

# 1. Canada National Parks (P17=Q16, P31=Q46169 or Q10891463 national park of Canada)
q_ca = """
SELECT ?item ?itemLabelEn ?wdpa ?osm ?iucnLabel ?area ?inception ?coord ?whs ?enWiki ?zhWiki WHERE {
  VALUES ?ptype { wd:Q46169 wd:Q1952852 wd:Q10891463 wd:Q21484214 }
  ?item wdt:P17 wd:Q16 ; wdt:P31 ?ptype ; wdt:P402 ?osm .
  OPTIONAL { ?item wdt:P809 ?wdpa . }
  OPTIONAL { ?item wdt:P814 ?iucn . ?iucn rdfs:label ?iucnLabel . FILTER(LANG(?iucnLabel)="en") }
  OPTIONAL { ?item wdt:P2046 ?area . }
  OPTIONAL { ?item wdt:P571 ?inception . }
  OPTIONAL { ?item wdt:P625 ?coord . }
  OPTIONAL { ?item wdt:P1435 ?whs . VALUES ?whs { wd:Q9259 wd:Q43113623 wd:Q16617071 } }
  OPTIONAL { ?enWiki schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }
  OPTIONAL { ?zhWiki schema:about ?item ; schema:isPartOf <https://zh.wikipedia.org/> . }
  OPTIONAL { ?item rdfs:label ?itemLabelEn . FILTER(LANG(?itemLabelEn)="en") }
}
"""
ca_rows = run_sparql("Canada National Parks (with OSM)", q_ca)
time.sleep(2.5)

# 2. Look up exact Wikidata QID for "AAAAA Tourist Attraction of China" (find via Huangshan Q35982 / Jiuzhaigou Q208046!)
q_find5a = """
SELECT ?itemLabel ?p ?v ?vLabel WHERE {
  VALUES ?item { wd:Q35982 wd:Q208046 wd:Q1046726 }
  ?item ?p ?v .
  FILTER(?p IN (wdt:P1435, wdt:P31, wdt:P166))
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,zh". }
}
"""
p5a = run_sparql("Inspect Huangshan/Jiuzhaigou 5A & WHS properties", q_find5a)
for b in p5a[:25]:
    print(f"  {val(b,'itemLabel')} | {val(b,'p').rsplit('/',1)[-1]} -> {val(b,'v').rsplit('/',1)[-1]} ({val(b,'vLabel')})", flush=True)
time.sleep(2.5)

# 3. Also query Europe additional National Parks (more countries: Ireland Q27, Iceland Q189, Netherlands Q55, Slovakia Q214, Hungary Q28, Bulgaria Q219, Slovenia Q215, Estonia Q191, Latvia Q211, Lithuania Q37)
q_eu2 = """
SELECT ?item ?itemLabelEn ?countryLabel ?wdpa ?osm ?iucnLabel ?area ?inception ?coord ?whs ?enWiki ?zhWiki WHERE {
  VALUES ?country { wd:Q27 wd:Q189 wd:Q55 wd:Q214 wd:Q28 wd:Q219 wd:Q215 wd:Q191 wd:Q211 wd:Q37 }
  ?item wdt:P17 ?country ; wdt:P31 wd:Q46169 ; wdt:P402 ?osm .
  ?country rdfs:label ?countryLabel . FILTER(LANG(?countryLabel)="en")
  OPTIONAL { ?item wdt:P809 ?wdpa . }
  OPTIONAL { ?item wdt:P814 ?iucn . ?iucn rdfs:label ?iucnLabel . FILTER(LANG(?iucnLabel)="en") }
  OPTIONAL { ?item wdt:P2046 ?area . }
  OPTIONAL { ?item wdt:P571 ?inception . }
  OPTIONAL { ?item wdt:P625 ?coord . }
  OPTIONAL { ?item wdt:P1435 ?whs . VALUES ?whs { wd:Q9259 wd:Q43113623 wd:Q16617071 } }
  OPTIONAL { ?enWiki schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }
  OPTIONAL { ?zhWiki schema:about ?item ; schema:isPartOf <https://zh.wikipedia.org/> . }
  OPTIONAL { ?item rdfs:label ?itemLabelEn . FILTER(LANG(?itemLabelEn)="en") }
}
"""
eu2_rows = run_sparql("Europe National Parks Batch 2 (with OSM)", q_eu2)

def save_sub(rows, out_path, reg, default_country=""):
    by_q = {}
    for b in rows:
        q = val(b, "item").rsplit("/", 1)[-1]
        if not q:
            continue
        rec = by_q.setdefault(q, {
            "qid": q, "region_group": reg,
            "country_label": val(b, "countryLabel") or default_country,
            "label_en": val(b, "itemLabelEn"), "label_local": "",
            "wdpa_id": val(b, "wdpa"), "osm_relation_id": val(b, "osm"),
            "iucn_cat": val(b, "iucnLabel"), "area_km2": val(b, "area"),
            "inception_year": val(b, "inception")[:4],
            "lat": "", "lon": "", "is_whs": bool(val(b, "whs")), "is_5a": False,
            "instance_types": reg,
            "en_wiki": val(b, "enWiki").split("/wiki/")[-1] if val(b, "enWiki") else "",
            "zh_wiki": val(b, "zhWiki").split("/wiki/")[-1] if val(b, "zhWiki") else "",
        })
        c = val(b, "coord")
        if c and "Point(" in c and not rec["lat"]:
            parts = c.split("Point(")[1].split(")")[0].split()
            if len(parts) == 2:
                rec["lat"], rec["lon"] = float(parts[1]), float(parts[0])
    if by_q:
        with open(out_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(next(iter(by_q.values())).keys()))
            w.writeheader()
            w.writerows(by_q.values())
        print(f"Saved {len(by_q)} unique QIDs -> {out_path}", flush=True)

save_sub(ca_rows, os.path.join(OUT_DIR, "wikidata_canada_np_raw.csv"), "North_America_Canada", "Canada")
save_sub(eu2_rows, os.path.join(OUT_DIR, "wikidata_europe_batch2_raw.csv"), "Europe_Batch2")
