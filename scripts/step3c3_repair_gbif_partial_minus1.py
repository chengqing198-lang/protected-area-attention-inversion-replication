"""Step 3c3: Repair ALL partial -1 GBIF sub-fields (iNat, eBird, PRESERVED_SPECIMEN, outer5km)
and reconcile outer >= core cleanly across all 726 protected areas."""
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
from shapely.geometry import Polygon, MultiPolygon, box
from shapely.geometry.polygon import orient

GPKG = './external_cache/polygons/master_cross_continental_pas_v1.gpkg'
OUT_CSV = str(Path(__file__).resolve().parents[1])
CACHE_JSON = './external_cache/api_cache/gbif_polygon_queries_cache_v1.json'
HEADERS = {"User-Agent": "ProtectedArea-Attention-Inversion/1.1 (academic)"}
GBIF_URL = "https://api.gbif.org/v1/occurrence/search"

def clean_ring_wkt(poly):
    poly = orient(Polygon([(c[0], c[1]) for c in poly.exterior.coords]), sign=1.0)
    raw = [(round(c[0], 4), round(c[1], 4)) for c in poly.exterior.coords]
    coords = []
    for pt in raw:
        if not coords or pt != coords[-1]:
            coords.append(pt)
    if len(coords) >= 2 and coords[0] != coords[-1]:
        coords.append(coords[0])
    if len(coords) < 4:
        return None
    xs = [c[0] for c in coords]
    if max(xs) - min(xs) > 180 or max(xs) > 180 or min(xs) < -180:
        return None
    return "POLYGON((" + ",".join(f"{x} {y}" for x, y in coords) + "))"

def get_wkts(geom):
    out = []
    if geom is None or geom.is_empty:
        return out
    # 1. Convex hull (guaranteed simple, valid in GBIF!)
    h = geom.convex_hull
    if isinstance(h, Polygon) and not h.is_empty:
        if len(h.exterior.coords) > 18:
            minx, miny, maxx, maxy = h.bounds
            h = h.simplify(max(maxx - minx, maxy - miny, 0.01) * 0.025, preserve_topology=True).convex_hull
        w = clean_ring_wkt(h)
        if w:
            out.append(("convex_hull", w))
    # 2. Clean bbox fallback
    minx, miny, maxx, maxy = [round(v, 4) for v in geom.bounds]
    if maxx - minx > 180 or maxx > 180 or minx < -180:
        cx, cy = round(geom.centroid.x, 4), round(geom.centroid.y, 4)
        minx, maxx = max(-179.9, cx - 0.15), min(179.9, cx + 0.15)
        miny, maxy = max(-89.9, cy - 0.15), min(89.9, cy + 0.15)
    if maxx - minx < 0.002: maxx += 0.002
    if maxy - miny < 0.002: maxy += 0.002
    out.append(("bbox_fallback", f"POLYGON(({minx} {miny},{maxx} {miny},{maxx} {maxy},{minx} {maxy},{minx} {miny}))"))
    return out

tls = threading.local()
def get_sess():
    if not hasattr(tls, "s"):
        s = requests.Session()
        s.headers.update(HEADERS)
        tls.s = s
    return tls.s

def gbif_count_robust(wkts, extra):
    s = get_sess()
    for mode, wkt in wkts:
        p = {"geometry": wkt, "hasCoordinate": "true", "limit": 0}
        p.update(extra)
        for att in range(5):
            try:
                r = s.get(GBIF_URL, params=p, timeout=(8, 25))
                if r.status_code == 200:
                    return int(r.json().get("count", 0)), mode
                if r.status_code == 400:
                    break  # try next fallback wkt!
                if r.status_code in (429, 500, 502, 503, 504):
                    time.sleep(1.5 * (att + 1))
            except Exception:
                time.sleep(1.5 * (att + 1))
    return -1, "failed"

core_gdf = gpd.read_file(GPKG, layer="core_polygons")
ea_core = core_gdf.to_crs("EPSG:6933")
outer5_wgs = gpd.GeoSeries(ea_core.geometry.buffer(5000.0), crs="EPSG:6933").to_crs("EPSG:4326")
cache = json.load(open(CACHE_JSON, "r", encoding="utf-8"))

# Identify EVERY PA needing ANY sub-field repair
todo = []
for idx, row in core_gdf.iterrows():
    pid = row["pa_id"]
    c = cache.get(pid, {})
    has_w = bool(row["has_wiki"])
    bad_core = any(c.get(k, -1) < 0 for k in ("core_gbif_human_obs", "core_gbif_inat", "core_gbif_ebird", "core_gbif_preserved_specimen"))
    bad_gw = has_w and (
        c.get("outer5km_gbif_human_obs", -1) < 0 or c.get("outer5km_gbif_inat", -1) < 0
        or c.get("outer5km_gbif_human_obs", -1) < c.get("core_gbif_human_obs", 0)
        or c.get("outer5km_gbif_inat", -1) < c.get("core_gbif_inat", 0)
    )
    if bad_core or bad_gw:
        todo.append((pid, row["geometry"], outer5_wgs.iloc[idx], has_w, bad_core, bad_gw))

print(f"GBIF partial -1 / reconciliation repair needed for {len(todo)}/{len(core_gdf)} PAs...", flush=True)

def repair_pa(pid, g_core, g_outer, has_w, bad_core, bad_gw):
    cur = dict(cache.get(pid, {}))
    wkts_c = get_wkts(g_core)
    wkts_o = get_wkts(g_outer)
    # If core and outer need reconciliation, use consistent convex_hull/bbox for both!
    reconcile_both = bad_gw and (cur.get("outer5km_gbif_human_obs", -1) < cur.get("core_gbif_human_obs", 0) or cur.get("outer5km_gbif_inat", -1) < cur.get("core_gbif_inat", 0))
    used_mode = cur.get("status", "ok")
    if cur.get("core_gbif_human_obs", -1) < 0 or reconcile_both:
        v, m = gbif_count_robust(wkts_c, {"basisOfRecord": "HUMAN_OBSERVATION"})
        if v >= 0:
            cur["core_gbif_human_obs"] = v
            if not str(used_mode).startswith("ok"): used_mode = f"ok_{m}"
    if cur.get("core_gbif_inat", -1) < 0 or reconcile_both:
        v, m = gbif_count_robust(wkts_c, {"datasetKey": "50c9509d-22c7-4a22-a47d-8c48425ef4a7"})
        if v >= 0: cur["core_gbif_inat"] = v
    if cur.get("core_gbif_ebird", -1) < 0:
        v, m = gbif_count_robust(wkts_c, {"datasetKey": "4fa7b334-ce0d-4e88-aaae-2e0c138d049e"})
        if v >= 0: cur["core_gbif_ebird"] = v
    if cur.get("core_gbif_preserved_specimen", -1) < 0:
        v, m = gbif_count_robust(wkts_c, {"basisOfRecord": "PRESERVED_SPECIMEN"})
        if v >= 0: cur["core_gbif_preserved_specimen"] = v
    if has_w and (cur.get("outer5km_gbif_human_obs", -1) < 0 or reconcile_both):
        v, _ = gbif_count_robust(wkts_o, {"basisOfRecord": "HUMAN_OBSERVATION"})
        if v >= 0:
            cur["outer5km_gbif_human_obs"] = max(v, cur.get("core_gbif_human_obs", 0))
            cur["gateway5km_ring_gbif_human_obs"] = max(0, cur["outer5km_gbif_human_obs"] - cur.get("core_gbif_human_obs", 0))
    if has_w and (cur.get("outer5km_gbif_inat", -1) < 0 or reconcile_both):
        v, _ = gbif_count_robust(wkts_o, {"datasetKey": "50c9509d-22c7-4a22-a47d-8c48425ef4a7"})
        if v >= 0:
            cur["outer5km_gbif_inat"] = max(v, cur.get("core_gbif_inat", 0))
            cur["gateway5km_ring_gbif_inat"] = max(0, cur["outer5km_gbif_inat"] - cur.get("core_gbif_inat", 0))
    if cur.get("core_gbif_human_obs", -1) >= 0 and not str(cur.get("status", "")).startswith("ok"):
        cur["status"] = used_mode if str(used_mode).startswith("ok") else "ok_repaired"
    return pid, cur

t0 = time.time()
done = 0
with ThreadPoolExecutor(max_workers=6) as ex:
    futs = [ex.submit(repair_pa, *j) for j in todo]
    for fut in as_completed(futs):
        pid, res = fut.result()
        cache[pid] = res
        done += 1
        if done % 40 == 0 or done == len(todo):
            print(f"  GBIF repaired {done}/{len(todo)} ({time.time()-t0:.1f}s)", flush=True)
            with open(CACHE_JSON, "w", encoding="utf-8") as cf:
                json.dump(cache, cf)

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
print(f"\n=== DONE GBIF FULL REPAIR -> {OUT_CSV} ===", flush=True)
for col in ["core_gbif_human_obs", "core_gbif_inat", "core_gbif_ebird", "core_gbif_preserved_specimen", "outer5km_gbif_human_obs", "outer5km_gbif_inat"]:
    print(f"  {col:32s}: valid={(out_df[col] >= 0).sum()}/{len(out_df)} | -1={(out_df[col] < 0).sum()}", flush=True)
