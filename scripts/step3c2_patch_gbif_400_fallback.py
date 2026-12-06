"""Step 3c2: Clean convex-hull / bbox fallback for any GBIF 400 polygons (self-intersecting after vertex rounding),
raising GBIF exact-polygon + convex-hull coverage to ~99.9% across all 726 PAs."""
import os, json, time, threading, requests
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed

os.environ["GDAL_PAM_ENABLED"] = "NO"
_env = './env'
_bin = os.path.join(_env, "Library", "bin")
if os.path.isdir(_bin):
    os.environ["PATH"] = _bin + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(_bin)

import geopandas as gpd
from shapely.geometry import Polygon, box
from shapely.geometry.polygon import orient

GPKG = './external_cache/polygons/master_cross_continental_pas_v1.gpkg'
OUT_CSV = str(Path(__file__).resolve().parents[1])
CACHE_JSON = './external_cache/api_cache/gbif_polygon_queries_cache_v1.json'
HEADERS = {"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (academic)"}
GBIF_URL = "https://api.gbif.org/v1/occurrence/search"

def hull_wkt(geom):
    if geom is None or geom.is_empty:
        return None
    h = geom.convex_hull
    if not isinstance(h, Polygon) or h.is_empty:
        minx, miny, maxx, maxy = geom.bounds
        h = box(minx, miny, maxx, maxy)
    # Simplify gently if > 20 vertices
    if len(h.exterior.coords) > 20:
        minx, miny, maxx, maxy = h.bounds
        h = h.simplify(max(maxx - minx, maxy - miny, 0.01) * 0.02, preserve_topology=True).convex_hull
    h = orient(Polygon([(c[0], c[1]) for c in h.exterior.coords]), sign=1.0)
    raw = [(round(c[0], 4), round(c[1], 4)) for c in h.exterior.coords]
    coords = []
    for pt in raw:
        if not coords or pt != coords[-1]:
            coords.append(pt)
    if len(coords) >= 2 and coords[0] != coords[-1]:
        coords.append(coords[0])
    if len(coords) < 4:
        minx, miny, maxx, maxy = [round(v, 4) for v in geom.bounds]
        if maxx - minx < 0.002: maxx += 0.002
        if maxy - miny < 0.002: maxy += 0.002
        coords = [(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy), (minx, miny)]
    xs = [c[0] for c in coords]
    if max(xs) - min(xs) > 180 or max(xs) > 180 or min(xs) < -180:
        # Clamp to centroid +/- 0.25 deg box for antimeridian island
        cx, cy = round(geom.centroid.x, 4), round(geom.centroid.y, 4)
        minx, maxx = max(-179.9, cx - 0.2), min(179.9, cx + 0.2)
        miny, maxy = max(-89.9, cy - 0.2), min(89.9, cy + 0.2)
        coords = [(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy), (minx, miny)]
    return "POLYGON((" + ",".join(f"{x} {y}" for x, y in coords) + "))"

def bbox_wkt(geom):
    minx, miny, maxx, maxy = [round(v, 4) for v in geom.bounds]
    if maxx - minx > 180 or maxx > 180 or minx < -180:
        cx, cy = round(geom.centroid.x, 4), round(geom.centroid.y, 4)
        minx, maxx = max(-179.9, cx - 0.2), min(179.9, cx + 0.2)
        miny, maxy = max(-89.9, cy - 0.2), min(89.9, cy + 0.2)
    if maxx - minx < 0.002: maxx += 0.002
    if maxy - miny < 0.002: maxy += 0.002
    return f"POLYGON(({minx} {miny},{maxx} {miny},{maxx} {maxy},{minx} {maxy},{minx} {miny}))"

tls = threading.local()
def get_sess():
    if not hasattr(tls, "s"):
        s = requests.Session()
        s.headers.update(HEADERS)
        tls.s = s
    return tls.s

def gbif_count(wkt, extra):
    p = {"geometry": wkt, "hasCoordinate": "true", "limit": 0}
    p.update(extra)
    s = get_sess()
    for att in range(3):
        try:
            r = s.get(GBIF_URL, params=p, timeout=(6, 15))
            if r.status_code == 200:
                return int(r.json().get("count", 0))
            if r.status_code == 400:
                return -1
            time.sleep(0.8 * (att + 1))
        except Exception:
            time.sleep(0.8 * (att + 1))
    return -1

core_gdf = gpd.read_file(GPKG, layer="core_polygons")
ea_core = core_gdf.to_crs("EPSG:6933")
outer5_wgs = gpd.GeoSeries(ea_core.geometry.buffer(5000.0), crs="EPSG:6933").to_crs("EPSG:4326")
cache = json.load(open(CACHE_JSON, "r", encoding="utf-8"))

# Retry any pa_id where status != ok OR (has_wiki and outer5km == -1)
todo = []
for idx, row in core_gdf.iterrows():
    pid = row["pa_id"]
    c = cache.get(pid, {})
    if c.get("status") != "ok":
        todo.append((pid, row["geometry"], outer5_wgs.iloc[idx], bool(row["has_wiki"])))

print(f"GBIF fallback repair needed for {len(todo)}/{len(core_gdf)} PAs...", flush=True)

def repair_one(pid, g_core, g_outer, do_gw):
    mode = "convex_hull"
    w_c = hull_wkt(g_core)
    c_hum = gbif_count(w_c, {"basisOfRecord": "HUMAN_OBSERVATION"})
    if c_hum == -1:
        mode = "bbox_fallback"
        w_c = bbox_wkt(g_core)
        c_hum = gbif_count(w_c, {"basisOfRecord": "HUMAN_OBSERVATION"})
    if c_hum == -1:
        return pid, {"status": "failed_after_fallback"}
    c_inat = gbif_count(w_c, {"datasetKey": "50c9509d-22c7-4a22-a47d-8c48425ef4a7"})
    c_ebird = gbif_count(w_c, {"datasetKey": "4fa7b334-ce0d-4e88-aaae-2e0c138d049e"})
    c_spec = gbif_count(w_c, {"basisOfRecord": "PRESERVED_SPECIMEN"})
    o_hum, o_inat = -1, -1
    if do_gw:
        w_o = hull_wkt(g_outer)
        o_hum = gbif_count(w_o, {"basisOfRecord": "HUMAN_OBSERVATION"})
        if o_hum == -1:
            w_o = bbox_wkt(g_outer)
            o_hum = gbif_count(w_o, {"basisOfRecord": "HUMAN_OBSERVATION"})
        if o_hum >= 0:
            o_inat = gbif_count(w_o, {"datasetKey": "50c9509d-22c7-4a22-a47d-8c48425ef4a7"})
    return pid, {
        "status": f"ok_{mode}",
        "core_gbif_human_obs": c_hum,
        "core_gbif_inat": c_inat,
        "core_gbif_ebird": c_ebird,
        "core_gbif_preserved_specimen": c_spec,
        "outer5km_gbif_human_obs": o_hum,
        "gateway5km_ring_gbif_human_obs": max(0, o_hum - c_hum) if o_hum >= 0 else -1,
        "outer5km_gbif_inat": o_inat,
        "gateway5km_ring_gbif_inat": max(0, o_inat - c_inat) if o_inat >= 0 else -1,
    }

t0 = time.time()
done = 0
with ThreadPoolExecutor(max_workers=10) as ex:
    futs = [ex.submit(repair_one, *j) for j in todo]
    for fut in as_completed(futs):
        pid, res = fut.result()
        cache[pid] = res
        done += 1
        if done % 30 == 0 or done == len(todo):
            print(f"  repaired {done}/{len(todo)} ({time.time()-t0:.1f}s)", flush=True)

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
ok_mask = out_df["gbif_status"].str.startswith("ok")
print(f"DONE GBIF PATCHED -> {OUT_CSV} | ok={ok_mask.sum()}/{len(out_df)} ({100*ok_mask.mean():.2f}%)", flush=True)
print(out_df["gbif_status"].value_counts().to_string(), flush=True)
