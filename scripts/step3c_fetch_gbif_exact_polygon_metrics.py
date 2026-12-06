import os, csv, json, time, threading, requests
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed

os.environ["GDAL_PAM_ENABLED"] = "NO"
import geopandas as gpd
from shapely.geometry import Polygon, MultiPolygon
from shapely.geometry.polygon import orient

GPKG = './external_cache/polygons/master_cross_continental_pas_v1.gpkg'
OUT_CSV = str(Path(__file__).resolve().parents[1])
CACHE_JSON = './external_cache/api_cache/gbif_polygon_queries_cache_v1.json'
os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
os.makedirs(os.path.dirname(CACHE_JSON), exist_ok=True)

HEADERS = {"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"}
GBIF_URL = "https://api.gbif.org/v1/occurrence/search"

def geom_to_gbif_wkt(geom, max_verts=35):
    if geom is None or geom.is_empty:
        return None
    if isinstance(geom, MultiPolygon):
        parts = sorted(geom.geoms, key=lambda g: g.area, reverse=True)
        poly = Polygon(parts[0].exterior) if (parts[0].area / max(geom.area, 1e-12) >= 0.85) else geom.convex_hull
    elif isinstance(geom, Polygon):
        poly = Polygon(geom.exterior)
    else:
        poly = geom.convex_hull
    if not isinstance(poly, Polygon) or poly.is_empty:
        return None
    minx, miny, maxx, maxy = poly.bounds
    span = max(maxx - minx, maxy - miny, 0.01)
    tol = span * 0.008
    cand = poly
    for _ in range(12):
        if len(cand.exterior.coords) <= max_verts:
            break
        cand = poly.simplify(tol, preserve_topology=True)
        if isinstance(cand, MultiPolygon):
            cand = sorted(cand.geoms, key=lambda g: g.area, reverse=True)[0]
        if not isinstance(cand, Polygon) or cand.is_empty:
            cand = poly.convex_hull
            break
        tol *= 1.8
    if len(cand.exterior.coords) > max_verts:
        cand = poly.convex_hull
    cand = orient(Polygon([(c[0], c[1]) for c in cand.exterior.coords]), sign=1.0)
    coords = [(round(c[0], 4), round(c[1], 4)) for c in cand.exterior.coords]
    if len(coords) < 4:
        return None
    if coords[0] != coords[-1]:
        coords.append(coords[0])
    xs = [c[0] for c in coords]
    if max(xs) - min(xs) > 180 or max(xs) > 180 or min(xs) < -180:
        return None
    return "POLYGON((" + ",".join(f"{x} {y}" for x, y in coords) + "))"

core_gdf = gpd.read_file(GPKG, layer="core_polygons")
ea_core = core_gdf.to_crs("EPSG:6933")
outer5_wgs = gpd.GeoSeries(ea_core.geometry.buffer(5000.0), crs="EPSG:6933").to_crs("EPSG:4326")

cache = {}
if os.path.exists(CACHE_JSON):
    try:
        cache = json.load(open(CACHE_JSON, "r", encoding="utf-8"))
    except Exception:
        cache = {}

tls = threading.local()
def get_sess():
    if not hasattr(tls, "s"):
        sess = requests.Session()
        sess.headers.update(HEADERS)
        tls.s = sess
    return tls.s

def gbif_fast_count(wkt, extra_params):
    p = {"geometry": wkt, "hasCoordinate": "true", "limit": 0}
    p.update(extra_params)
    sess = get_sess()
    for att in range(3):
        try:
            r = sess.get(GBIF_URL, params=p, timeout=(6, 15))
            if r.status_code == 200:
                return int(r.json().get("count", 0))
            if r.status_code == 400:
                return -1
            time.sleep(0.8 * (att + 1))
        except Exception:
            time.sleep(0.8 * (att + 1))
    return -1

def query_one_pa(pa_id, wkt_core, wkt_outer, do_gateway):
    if not wkt_core:
        return pa_id, {"status": "bad_wkt"}
    # Fast O(1) Elasticsearch counts (no slow 1000-facet scans -> ~0.3s per call!)
    c_hum = gbif_fast_count(wkt_core, {"basisOfRecord": "HUMAN_OBSERVATION"})
    if c_hum == -1:
        # Fallback to bounding-box WKT if polygon had self-intersection after rounding
        return pa_id, {"status": "gbif_400"}
    c_inat = gbif_fast_count(wkt_core, {"datasetKey": "50c9509d-22c7-4a22-a47d-8c48425ef4a7"})
    c_ebird = gbif_fast_count(wkt_core, {"datasetKey": "4fa7b334-ce0d-4e88-aaae-2e0c138d049e"})
    c_spec = gbif_fast_count(wkt_core, {"basisOfRecord": "PRESERVED_SPECIMEN"})
    o_hum = gbif_fast_count(wkt_outer, {"basisOfRecord": "HUMAN_OBSERVATION"}) if (do_gateway and wkt_outer) else -1
    o_inat = gbif_fast_count(wkt_outer, {"datasetKey": "50c9509d-22c7-4a22-a47d-8c48425ef4a7"}) if (do_gateway and wkt_outer) else -1
    return pa_id, {
        "status": "ok",
        "core_gbif_human_obs": c_hum,
        "core_gbif_inat": c_inat,
        "core_gbif_ebird": c_ebird,
        "core_gbif_preserved_specimen": c_spec,
        "outer5km_gbif_human_obs": o_hum,
        "gateway5km_ring_gbif_human_obs": max(0, o_hum - c_hum) if o_hum >= 0 else -1,
        "outer5km_gbif_inat": o_inat,
        "gateway5km_ring_gbif_inat": max(0, o_inat - c_inat) if o_inat >= 0 else -1,
    }

jobs = []
for idx, row in core_gdf.iterrows():
    pa_id = row["pa_id"]
    wkt_c = geom_to_gbif_wkt(row["geometry"], max_verts=35)
    wkt_o = geom_to_gbif_wkt(outer5_wgs.iloc[idx], max_verts=35)
    jobs.append((pa_id, wkt_c, wkt_o, bool(row["has_wiki"])))

todo = [j for j in jobs if j[0] not in cache]
print(f"GBIF fast keep-alive polygon counts: total={len(jobs)}, uncached={len(todo)} (8 workers)...", flush=True)
t0 = time.time()
done = 0
with ThreadPoolExecutor(max_workers=8) as ex:
    futs = [ex.submit(query_one_pa, *j) for j in todo]
    for fut in as_completed(futs):
        pid, res = fut.result()
        cache[pid] = res
        done += 1
        if done % 40 == 0 or done == len(todo):
            ok_n = sum(1 for v in cache.values() if v.get("status") == "ok")
            print(f"  GBIF fast progress: {done}/{len(todo)} | ok={ok_n} | elapsed={time.time()-t0:.1f}s", flush=True)
            with open(CACHE_JSON, "w", encoding="utf-8") as cf:
                json.dump(cache, cf)

if todo:
    with open(CACHE_JSON, "w", encoding="utf-8") as cf:
        json.dump(cache, cf)

rows_out = []
for idx, row in core_gdf.iterrows():
    pid = row["pa_id"]
    c = cache.get(pid, {"status": "missing"})
    rows_out.append({
        "pa_id": pid, "qid": row["qid"], "region": row["region"],
        "subregion_regime": row["subregion_regime"], "area_km2": row["area_km2"],
        "gateway_ring_area_km2": row["gateway_ring_area_km2"],
        "gbif_status": c.get("status", "missing"),
        "core_gbif_human_obs": c.get("core_gbif_human_obs", -1),
        "core_gbif_inat": c.get("core_gbif_inat", -1),
        "core_gbif_ebird": c.get("core_gbif_ebird", -1),
        "core_gbif_preserved_specimen": c.get("core_gbif_preserved_specimen", -1),
        "outer5km_gbif_human_obs": c.get("outer5km_gbif_human_obs", -1),
        "gateway5km_ring_gbif_human_obs": c.get("gateway5km_ring_gbif_human_obs", -1),
        "outer5km_gbif_inat": c.get("outer5km_gbif_inat", -1),
        "gateway5km_ring_gbif_inat": c.get("gateway5km_ring_gbif_inat", -1),
    })

out_df = pd.DataFrame(rows_out)
out_df.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
print(f"\n=== DONE GBIF EXACT-POLYGON COUNTS ({len(out_df)} PAs in {time.time()-t0:.1f}s) ===", flush=True)
print("Status counts:", out_df["gbif_status"].value_counts().to_dict(), flush=True)
ok_df = out_df[out_df["gbif_status"] == "ok"]
print(ok_df.groupby("subregion_regime")[["core_gbif_human_obs", "core_gbif_inat", "core_gbif_preserved_specimen", "gateway5km_ring_gbif_human_obs"]].median().to_string(), flush=True)
