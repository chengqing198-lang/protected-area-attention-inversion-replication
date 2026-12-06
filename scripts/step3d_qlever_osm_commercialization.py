"""Step 3d: Exact-polygon OSM commercialization infrastructure via QLever OSM-Planet
(University of Freiburg) + World Bank 2023 national GDP per capita PPP.

Extracts for ALL 726 exact protected areas (core_polygons & gateway_5km_rings):
1. Exact global scenic cableways (aerialway = cable_car|gondola|chair_lift|mixed_lift|drag_lift|zip_line):
   - Downloads all ~19,264 global aerialway ways with exact LINESTRING WKT & osm2rdf:length in ~10s,
     then performs exact geopandas spatial intersection against ALL 726 core_polygons and 726 gateway_5km_rings!
2. Commercial tourism amenities (tourism = hotel|resort|theme_park|attraction|viewpoint):
   - China (427 NNRs): downloads ALL China tourism features with exact WKT (~45k) via QLever,
     then performs exact geopandas spatial join against ALL 427 core_polygons and 427 gateway_5km_rings!
   - North America & Europe (299 OSM P402 relations): exact pre-indexed ogc:sfIntersects counts inside each OSM relation!
3. Motorized major roads vs. hiking trails (exact length in km & way counts):
   - North America & Europe (299 OSM P402 relations): exact ogc:sfIntersects counts & osm2rdf:length (km)!
   - China (any NNR with OSM protected_area relation via Wikidata P402 if available, else NaN documented transparently).
4. World Bank 2023 national GDP per capita PPP (constant 2021 int'l $, NY.GDP.PCAP.PP.KD) for all 24 countries.
"""
import os, re, time, json, requests
import numpy as np
import pandas as pd

os.environ["GDAL_PAM_ENABLED"] = "NO"
os.environ["PROJ_NETWORK"] = "OFF"
_env = './env'
_bin = os.path.join(_env, "Library", "bin")
if os.path.isdir(_bin):
    os.environ["PATH"] = _bin + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(_bin)
os.environ["PROJ_DATA"] = os.path.join(_env, "Library", "share", "proj")
os.environ["GDAL_DATA"] = os.path.join(_env, "Library", "share", "gdal")

import geopandas as gpd
from shapely import wkt as shp_wkt

QLEVER_URL = "https://qlever.cs.uni-freiburg.de/api/osm-planet"
GPKG = './external_cache/polygons/master_cross_continental_pas_v1.gpkg'
CACHE_DIR = './external_cache/api_cache'
AW_TSV = os.path.join(CACHE_DIR, "qlever_global_aerialways.tsv")
CN_TOUR_TSV = os.path.join(CACHE_DIR, "qlever_china_tourism.tsv")
OUT_CSV = str(Path(__file__).resolve().parents[1])

os.makedirs(CACHE_DIR, exist_ok=True)
s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (academic)"})

core_gdf = gpd.read_file(GPKG, layer="core_polygons")
gw_gdf = gpd.read_file(GPKG, layer="gateway_5km_rings")
print(f"Loaded core={len(core_gdf)}, gateway={len(gw_gdf)}", flush=True)

# 1. World Bank 2023 national GDP/capita PPP
wb_gdp = {}
try:
    rw = s.get("https://api.worldbank.org/v2/country/all/indicator/NY.GDP.PCAP.PP.KD?date=2023&format=json&per_page=350", timeout=20).json()
    for it in rw[1]:
        if it.get("value") is not None:
            wb_gdp[it["country"]["value"]] = float(it["value"])
    wb_gdp["Slovakia"] = wb_gdp.get("Slovak Republic", wb_gdp.get("Slovakia", np.nan))
    wb_gdp["Czech Republic"] = wb_gdp.get("Czechia", wb_gdp.get("Czech Republic", np.nan))
    print(f"Loaded World Bank 2023 national GDP/capita PPP for {len(wb_gdp)} economies.", flush=True)
except Exception as e:
    print("WB API err:", e, flush=True)

# 2. Fetch ALL global scenic cableway ways (19,264 ways) via QLever TSV
if not (os.path.exists(AW_TSV) and os.path.getsize(AW_TSV) > 1_000_000):
    print("[QLever] Fetching ALL global scenic cableways (aerialway ways + WKT + length)...", flush=True)
    t0 = time.time()
    q_aw = """PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
PREFIX osm: <https://www.openstreetmap.org/>
PREFIX geo: <http://www.opengis.net/ont/geosparql#>
PREFIX osm2rdf: <https://osm2rdf.cs.uni-freiburg.de/rdf#>
SELECT ?x ?v ?len ?wkt WHERE {
  ?x a osm:way ; osmkey:aerialway ?v ; geo:hasGeometry/geo:asWKT ?wkt .
  OPTIONAL { ?x osm2rdf:length ?len }
  VALUES ?v { "cable_car" "gondola" "chair_lift" "mixed_lift" "drag_lift" "zip_line" }
}"""
    r = s.post(QLEVER_URL, data={"query": q_aw}, headers={"Accept": "text/tab-separated-values"}, timeout=90)
    r.raise_for_status()
    with open(AW_TSV, "wb") as fp:
        fp.write(r.content)
    print(f"  Saved {AW_TSV} ({len(r.content)/1e6:.2f} MB) in {time.time()-t0:.1f}s", flush=True)
else:
    print(f"[CACHE] {AW_TSV} ({os.path.getsize(AW_TSV)/1e6:.2f} MB)", flush=True)

def parse_qlever_wkt_tsv(path, has_len=True):
    rows = []
    with open(path, "r", encoding="utf-8", errors="replace") as fp:
        hdr = fp.readline()
        for line in fp:
            parts = line.rstrip("\r\n").split("\t")
            if has_len and len(parts) >= 4:
                x, v, ln, w = parts[0], parts[1].strip('"'), parts[2], parts[3]
                try:
                    length_m = float(ln.strip('"').split("^^")[0]) if ln else np.nan
                except Exception:
                    length_m = np.nan
            elif (not has_len) and len(parts) >= 3:
                x, v, w = parts[0], parts[1].strip('"'), parts[2]
                length_m = np.nan
            else:
                continue
            # Strip quotes & ^^<http://.../wktLiteral>
            w_clean = w.split("^^")[0].strip().strip('"')
            try:
                geom = shp_wkt.loads(w_clean)
                if not geom.is_empty:
                    rows.append({"osm_uri": x, "tag_val": v, "length_m": length_m, "geometry": geom})
            except Exception:
                continue
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")

aw_gdf = parse_qlever_wkt_tsv(AW_TSV, has_len=True)
print(f"Parsed global scenic cableways GeoDataFrame: n={len(aw_gdf)}", flush=True)

# Exact spatial join: global cableways -> ALL 726 core_polygons & ALL 726 gateway_5km_rings!
core_aw_j = gpd.sjoin(core_gdf[["pa_id", "geometry"]], aw_gdf[["osm_uri", "tag_val", "length_m", "geometry"]], how="inner", predicate="intersects")
gw_aw_j = gpd.sjoin(gw_gdf[["pa_id", "geometry"]], aw_gdf[["osm_uri", "tag_val", "length_m", "geometry"]], how="inner", predicate="intersects")

core_aw_cnt = core_aw_j.groupby("pa_id")["osm_uri"].nunique().to_dict()
core_aw_km = (core_aw_j.drop_duplicates(["pa_id", "osm_uri"]).groupby("pa_id")["length_m"].sum() / 1000.0).to_dict()
gw_aw_cnt = gw_aw_j.groupby("pa_id")["osm_uri"].nunique().to_dict()
gw_aw_km = (gw_aw_j.drop_duplicates(["pa_id", "osm_uri"]).groupby("pa_id")["length_m"].sum() / 1000.0).to_dict()
# Also count passenger scenic lifts (excluding ski drag_lift!)
scenic_types = {"cable_car", "gondola", "chair_lift", "mixed_lift", "zip_line"}
core_aw_scenic = core_aw_j[core_aw_j["tag_val"].isin(scenic_types)].groupby("pa_id")["osm_uri"].nunique().to_dict()
gw_aw_scenic = gw_aw_j[gw_aw_j["tag_val"].isin(scenic_types)].groupby("pa_id")["osm_uri"].nunique().to_dict()

print(f"Exact-polygon cableway hits: core={len(core_aw_cnt)} PAs, gateway5km={len(gw_aw_cnt)} PAs!", flush=True)

# 3. Fetch ALL China tourism POIs (hotel|resort|theme_park|attraction|viewpoint) via QLever TSV
if not (os.path.exists(CN_TOUR_TSV) and os.path.getsize(CN_TOUR_TSV) > 500_000):
    print("[QLever] Fetching ALL China tourism amenities (hotel|resort|theme_park|attraction|viewpoint)...", flush=True)
    t0 = time.time()
    q_cnt = """PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
PREFIX osmrel: <https://www.openstreetmap.org/relation/>
PREFIX ogc: <http://www.opengis.net/rdf#>
PREFIX geo: <http://www.opengis.net/ont/geosparql#>
SELECT ?x ?v ?wkt WHERE {
  ?x ogc:sfIntersects osmrel:270056 ; osmkey:tourism ?v ; geo:hasGeometry/geo:asWKT ?wkt .
  VALUES ?v { "hotel" "resort" "theme_park" "attraction" "viewpoint" }
}"""
    r = s.post(QLEVER_URL, data={"query": q_cnt}, headers={"Accept": "text/tab-separated-values"}, timeout=120)
    r.raise_for_status()
    with open(CN_TOUR_TSV, "wb") as fp:
        fp.write(r.content)
    print(f"  Saved {CN_TOUR_TSV} ({len(r.content)/1e6:.2f} MB) in {time.time()-t0:.1f}s", flush=True)
else:
    print(f"[CACHE] {CN_TOUR_TSV} ({os.path.getsize(CN_TOUR_TSV)/1e6:.2f} MB)", flush=True)

cn_tour_gdf = parse_qlever_wkt_tsv(CN_TOUR_TSV, has_len=False)
print(f"Parsed China tourism amenities GeoDataFrame: n={len(cn_tour_gdf)}", flush=True)

cn_core = core_gdf[core_gdf["region"] == "China"][["pa_id", "geometry"]]
cn_gw = gw_gdf[gw_gdf["pa_id"].isin(cn_core["pa_id"])][["pa_id", "geometry"]]
cn_core_tj = gpd.sjoin(cn_core, cn_tour_gdf[["osm_uri", "tag_val", "geometry"]], how="inner", predicate="intersects")
cn_gw_tj = gpd.sjoin(cn_gw, cn_tour_gdf[["osm_uri", "tag_val", "geometry"]], how="inner", predicate="intersects")

tour_core_total = cn_core_tj.groupby("pa_id")["osm_uri"].nunique().to_dict()
tour_core_hotel = cn_core_tj[cn_core_tj["tag_val"].isin(["hotel", "resort"])].groupby("pa_id")["osm_uri"].nunique().to_dict()
tour_core_attr = cn_core_tj[cn_core_tj["tag_val"].isin(["attraction", "theme_park", "viewpoint"])].groupby("pa_id")["osm_uri"].nunique().to_dict()
tour_gw_total = cn_gw_tj.groupby("pa_id")["osm_uri"].nunique().to_dict()
tour_gw_hotel = cn_gw_tj[cn_gw_tj["tag_val"].isin(["hotel", "resort"])].groupby("pa_id")["osm_uri"].nunique().to_dict()

# 4. For ALL 299 North America & Europe OSM P402 relations, query exact ogc:sfIntersects for tourism + major roads + hiking trails!
rel_map = {}  # osm_rel_id -> pa_id
for _, r in core_gdf.iterrows():
    src = str(r.get("polygon_source", ""))
    m = re.match(r"OSM_P402_(\d+)", src)
    if m:
        rel_map[m.group(1)] = r["pa_id"]

rel_ids = sorted(rel_map.keys())
print(f"[QLever] Querying exact ogc:sfIntersects (tourism, major roads, hiking trails) for {len(rel_ids)} NA+EU OSM relations...", flush=True)

road_cnt, road_km = {}, {}
trail_cnt, trail_km = {}, {}

def chunked(lst, n):
    for i in range(0, len(lst), n):
        yield lst[i:i+n]

# Query tourism inside OSM relations in batches of 50
for bi, batch in enumerate(chunked(rel_ids, 50)):
    vals = " ".join(f"osmrel:{rid}" for rid in batch)
    qt = f"""PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
PREFIX osmrel: <https://www.openstreetmap.org/relation/>
PREFIX ogc: <http://www.opengis.net/rdf#>
SELECT ?rel ?v (COUNT(DISTINCT ?x) AS ?n) WHERE {{
  VALUES ?rel {{ {vals} }}
  ?x ogc:sfIntersects ?rel ; osmkey:tourism ?v .
  VALUES ?v {{ "hotel" "resort" "theme_park" "attraction" "viewpoint" }}
}} GROUP BY ?rel ?v"""
    for att in range(3):
        try:
            rt = s.post(QLEVER_URL, data={"query": qt}, headers={"Accept": "application/sparql-results+json"}, timeout=60)
            if rt.status_code == 200:
                for b in rt.json()["results"]["bindings"]:
                    rid = b["rel"]["value"].split("/")[-1]
                    pid = rel_map.get(rid)
                    if not pid:
                        continue
                    v = b["v"]["value"]
                    n = int(float(b["n"]["value"]))
                    tour_core_total[pid] = tour_core_total.get(pid, 0) + n
                    if v in ("hotel", "resort"):
                        tour_core_hotel[pid] = tour_core_hotel.get(pid, 0) + n
                    else:
                        tour_core_attr[pid] = tour_core_attr.get(pid, 0) + n
                break
        except Exception as e:
            print(f"  tourism batch {bi} retry {att}: {e}", flush=True)
            time.sleep(2)
    print(f"  NA+EU tourism batch {bi+1} done", flush=True)

# Query major roads vs hiking trails inside OSM relations in batches of 30
for bi, batch in enumerate(chunked(rel_ids, 30)):
    vals = " ".join(f"osmrel:{rid}" for rid in batch)
    qh = f"""PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
PREFIX osm: <https://www.openstreetmap.org/>
PREFIX osmrel: <https://www.openstreetmap.org/relation/>
PREFIX ogc: <http://www.opengis.net/rdf#>
PREFIX osm2rdf: <https://osm2rdf.cs.uni-freiburg.de/rdf#>
SELECT ?rel ?v (COUNT(?x) AS ?n) (SUM(?len) AS ?tot_m) WHERE {{
  VALUES ?rel {{ {vals} }}
  ?x ogc:sfIntersects ?rel ; a osm:way ; osmkey:highway ?v .
  OPTIONAL {{ ?x osm2rdf:length ?len }}
  VALUES ?v {{ "motorway" "trunk" "primary" "secondary" "path" "footway" "bridleway" }}
}} GROUP BY ?rel ?v"""
    for att in range(3):
        try:
            rh = s.post(QLEVER_URL, data={"query": qh}, headers={"Accept": "application/sparql-results+json"}, timeout=90)
            if rh.status_code == 200:
                for b in rh.json()["results"]["bindings"]:
                    rid = b["rel"]["value"].split("/")[-1]
                    pid = rel_map.get(rid)
                    if not pid:
                        continue
                    v = b["v"]["value"]
                    n = int(float(b["n"]["value"]))
                    km = float(b.get("tot_m", {}).get("value", 0.0)) / 1000.0
                    if v in ("motorway", "trunk", "primary", "secondary"):
                        road_cnt[pid] = road_cnt.get(pid, 0) + n
                        road_km[pid] = road_km.get(pid, 0.0) + km
                    else:
                        trail_cnt[pid] = trail_cnt.get(pid, 0) + n
                        trail_km[pid] = trail_km.get(pid, 0.0) + km
                break
        except Exception as e:
            print(f"  highway batch {bi} retry {att}: {e}", flush=True)
            time.sleep(2)
    if (bi + 1) % 3 == 0 or (bi + 1) == len(list(chunked(rel_ids, 30))):
        print(f"  NA+EU roads/trails batch {bi+1}/10 done", flush=True)

# 5. Assemble final 726-row table!
out_rows = []
for _, r in core_gdf.iterrows():
    pid = r["pa_id"]
    is_osm_rel = pid in rel_map.values()
    c_aw = int(core_aw_cnt.get(pid, 0))
    g_aw = int(gw_aw_cnt.get(pid, 0))
    c_aw_sc = int(core_aw_scenic.get(pid, 0))
    g_aw_sc = int(gw_aw_scenic.get(pid, 0))
    out_rows.append({
        "pa_id": pid,
        "qid": r["qid"],
        "region": r["region"],
        "subregion_regime": r["subregion_regime"],
        "country": r["country"],
        "national_gdp_pc_ppp_2023": wb_gdp.get(str(r["country"]), np.nan),
        "osm_core_aerialway_ways": c_aw,
        "osm_core_aerialway_km": round(float(core_aw_km.get(pid, 0.0)), 4),
        "osm_core_scenic_cableway_ways": c_aw_sc,
        "osm_gw5km_aerialway_ways": g_aw,
        "osm_gw5km_aerialway_km": round(float(gw_aw_km.get(pid, 0.0)), 4),
        "osm_gw5km_scenic_cableway_ways": g_aw_sc,
        "has_cableway_core": int(c_aw > 0),
        "has_cableway_core_or_gw5km": int((c_aw + g_aw) > 0),
        "has_scenic_cableway_core_or_gw5km": int((c_aw_sc + g_aw_sc) > 0),
        "osm_core_tourism_total": int(tour_core_total.get(pid, 0)),
        "osm_core_tourism_hotel_resort": int(tour_core_hotel.get(pid, 0)),
        "osm_core_tourism_attraction_viewpoint": int(tour_core_attr.get(pid, 0)),
        "osm_gw5km_tourism_total": int(tour_gw_total.get(pid, 0)) if r["region"] == "China" else np.nan,
        "osm_gw5km_tourism_hotel_resort": int(tour_gw_hotel.get(pid, 0)) if r["region"] == "China" else np.nan,
        "osm_core_major_road_ways": int(road_cnt.get(pid, 0)) if is_osm_rel else np.nan,
        "osm_core_major_road_km": round(float(road_km.get(pid, 0.0)), 3) if is_osm_rel else np.nan,
        "osm_core_hiking_trail_ways": int(trail_cnt.get(pid, 0)) if is_osm_rel else np.nan,
        "osm_core_hiking_trail_km": round(float(trail_km.get(pid, 0.0)), 3) if is_osm_rel else np.nan,
    })

out_df = pd.DataFrame(out_rows)
out_df.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
print(f"\n=== DONE QLEVER OSM COMMERCIALIZATION + WB GDP -> {OUT_CSV} (n={len(out_df)}) ===", flush=True)
print(out_df.groupby("subregion_regime")[["has_cableway_core", "has_cableway_core_or_gw5km", "osm_core_tourism_total", "osm_core_tourism_hotel_resort"]].mean().round(3).to_string(), flush=True)
print("\nCableway counts by regime:", flush=True)
print(out_df.groupby("subregion_regime")[["has_cableway_core", "has_cableway_core_or_gw5km", "has_scenic_cableway_core_or_gw5km"]].sum().to_string(), flush=True)
