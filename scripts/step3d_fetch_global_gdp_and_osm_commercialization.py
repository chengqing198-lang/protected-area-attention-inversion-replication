import os, json, time, zipfile, requests
import numpy as np
import pandas as pd

os.environ["GDAL_PAM_ENABLED"] = "NO"
import geopandas as gpd

CACHE_RAST = './external_cache/rasters'
GPKG = './external_cache/polygons/master_cross_continental_pas_v1.gpkg'
OUT_GDP = str(Path(__file__).resolve().parents[1])
OSM_CACHE = './external_cache/api_cache/osm_commercialization_cache_v1.json'

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})

# 1. Fetch TRUE GLOBAL gridded GDP per capita PPP from Dryad (Kummu et al. 2018 Scientific Data, doi:10.5061/dryad.dk1j0) OR Zenodo 13943886 (Kummu et al. 2025 Scientific Data global 5-arcmin GDP 1990-2022!)
print("=== 1. Locating & downloading TRUE GLOBAL Kummu Gridded GDP (1990-2022 / 1990-2015) ===", flush=True)
global_gdp_file = None
for rec_id, desc in [("13943886", "Kummu2025_Global_GDP_v1"), ("13221048", "GDP9015")]:
    try:
        r = s.get(f"https://zenodo.org/api/records/{rec_id}", timeout=15)
        if r.status_code == 200:
            d = r.json()
            print(f"Zenodo {rec_id}: {d.get('metadata',{}).get('title')}", flush=True)
            for f in d.get("files", []):
                print(f"  file: {f['key']} ({f['size']/1e6:.1f} MB)", flush=True)
    except Exception:
        pass

# Also check Dryad 10.5061/dryad.dk1j0 (canonical Kummu et al. 2018 global GDP_per_capita_PPP_1990_2015_v2.nc ~118 MB!)
try:
    rd = s.get("https://datadryad.org/api/v2/datasets/doi%3A10.5061%2Fdryad.dk1j0/versions", timeout=15)
    if rd.status_code == 200:
        vers = rd.json().get("_embedded", {}).get("stash:versions", [])
        if vers:
            vf_url = "https://datadryad.org" + vers[-1]["_links"]["stash:files"]["href"]
            rf = s.get(vf_url, timeout=15).json()
            for f in rf.get("_embedded", {}).get("stash:files", []):
                print(f"  Dryad dk1j0: {f['path']} ({f['size']/1e6:.1f} MB) -> {f['_links']['stash:download']['href']}", flush=True)
                if f["path"] == "GDP_per_capita_PPP_1990_2015_v2.nc":
                    dest = os.path.join(CACHE_RAST, "GLOBAL_Kummu_GDP_per_capita_PPP_1990_2015_v2.nc")
                    if not (os.path.exists(dest) and os.path.getsize(dest) > 50_000_000):
                        dl_url = "https://datadryad.org" + f["_links"]["stash:download"]["href"]
                        t0 = time.time()
                        print(f"  [DL START] {dest}...", flush=True)
                        with s.get(dl_url, stream=True, timeout=(15, 120)) as dr:
                            dr.raise_for_status()
                            got = 0
                            with open(dest + ".part", "wb") as fp:
                                for ch in dr.iter_content(chunk_size=1024*512):
                                    if ch:
                                        fp.write(ch)
                                        got += len(ch)
                            os.replace(dest + ".part", dest)
                        print(f"  [DL OK {time.time()-t0:.1f}s] {got/1e6:.1f} MB", flush=True)
                    global_gdp_file = dest
except Exception as e:
    print("Dryad check err:", e, flush=True)

# 2. Extract global GDP per capita for ALL 726 polygons (from true global Kummu NetCDF via ctypes netcdf or rasterio + World Bank national fallback!)
core_gdf = gpd.read_file(GPKG, layer="core_polygons")

# Also fetch official World Bank 2023 GDP per capita PPP (constant 2021 int'l $) for all 24 countries via World Bank public API (1 call = 1s!)
wb_gdp = {}
try:
    rw = s.get("https://api.worldbank.org/v2/country/all/indicator/NY.GDP.PCAP.PP.KD?date=2023&format=json&per_page=350", timeout=15).json()
    for it in rw[1]:
        if it.get("value") is not None:
            wb_gdp[it["country"]["value"]] = float(it["value"])
    # Map naming variants
    wb_gdp["Slovakia"] = wb_gdp.get("Slovak Republic", wb_gdp.get("Slovakia", np.nan))
    wb_gdp["Czech Republic"] = wb_gdp.get("Czechia", wb_gdp.get("Czech Republic", np.nan))
    print(f"Loaded World Bank 2023 national GDP/capita PPP for {len(wb_gdp)} economies.", flush=True)
except Exception as e:
    print("WB API err:", e, flush=True)

subnat_gdp = [np.nan] * len(core_gdf)
if global_gdp_file and os.path.exists(global_gdp_file):
    import rasterio
    from rasterio.mask import mask as rio_mask
    # Check if rasterio/GDAL opens the global NetCDF subdataset directly
    try:
        sub_uri = f'NETCDF:"{global_gdp_file}":GDP_per_capita_PPP'
        with rasterio.open(sub_uri) as src:
            print(f"Opened global Kummu GDP NetCDF: shape={src.shape}, bands={src.count}, bounds={src.bounds}", flush=True)
            band_idx = src.count  # latest year 2015
            arr = src.read(band_idx).astype(np.float64)
            nd = src.nodata
            if nd is not None:
                arr[arr == nd] = np.nan
            arr[arr <= 0] = np.nan
            tf = src.transform
            H, W = arr.shape
            for i, r in core_gdf.iterrows():
                lon, lat = float(r["lon"]), float(r["lat"])
                col, row_i = ~tf * (lon, lat)
                ci, ri = int(round(col)), int(round(row_i))
                # Sample mean over small window covering polygon bbox, fallback to nearest valid within 5 cells (~45 km)
                minx, miny, maxx, maxy = r["geometry"].bounds
                c0, r1 = ~tf * (minx, miny)
                c1, r0 = ~tf * (maxx, maxy)
                r0i, r1i = max(0, int(min(r0, r1))), min(H - 1, int(max(r0, r1)))
                c0i, c1i = max(0, int(min(c0, c1))), min(W - 1, int(max(c0, c1)))
                patch = arr[r0i:r1i+1, c0i:c1i+1]
                vals = patch[np.isfinite(patch)]
                if len(vals) == 0:
                    r0b, r1b = max(0, ri - 5), min(H - 1, ri + 5)
                    c0b, c1b = max(0, ci - 5), min(W - 1, ci + 5)
                    patch2 = arr[r0b:r1b+1, c0b:c1b+1]
                    vals = patch2[np.isfinite(patch2)]
                if len(vals) > 0:
                    subnat_gdp[i] = float(np.mean(vals))
            print(f"Subnational Kummu global GDP coverage: {np.isfinite(subnat_gdp).sum()}/{len(core_gdf)}", flush=True)
    except Exception as e:
        print("Global Kummu NetCDF read err:", e, flush=True)

# 3. Query OSM Overpass API for inside-bbox Commercialization Infrastructure on ALL 456 Wiki-linked PAs!
#    Count: (a) aerialway (cable_car|gondola|chair_lift|mixed_lift|drag_lift) = Scenic Cableways/Lifts!
#           (b) tourism=hotel|resort|theme_park|attraction|viewpoint = Commercial Scenic Amenities!
#           (c) highway=motorway|trunk|primary|secondary = Paved Major Highways vs highway=path|footway = Hiking Trails!
#    To be ultra-fast & polite to Overpass (0 rate-limit errors!), group parks OR query compact `out count;` per PA bbox (each `out count;` returns tiny 100-byte JSON in ~0.4s!) with 2 polite workers + disk cache!
osm_cache = {}
if os.path.exists(OSM_CACHE):
    try:
        osm_cache = json.load(open(OSM_CACHE, "r", encoding="utf-8"))
    except Exception:
        osm_cache = {}

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

def query_osm_commercial(pa_id, geom, idx_i):
    if pa_id in osm_cache:
        return pa_id, osm_cache[pa_id]
    minx, miny, maxx, maxy = geom.bounds
    # Clamp huge Arctic/desert polygons > 2.5 deg span to central 1.5x1.5 deg window around core so Overpass never times out!
    cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
    if (maxx - minx) > 2.0:
        minx, maxx = cx - 1.0, cx + 1.0
    if (maxy - miny) > 2.0:
        miny, maxy = cy - 1.0, cy + 1.0
    bbox = f"{miny:.4f},{minx:.4f},{maxy:.4f},{maxx:.4f}"
    ql = f"""[out:json][timeout:18];
(
  way["aerialway"~"cable_car|gondola|chair_lift|mixed_lift|drag_lift|zip_line"]({bbox});
)->.aw;
.aw out count;
(
  node["tourism"~"hotel|resort|theme_park|attraction|viewpoint"]({bbox});
  way["tourism"~"hotel|resort|theme_park|attraction|viewpoint"]({bbox});
)->.tm;
.tm out count;
(
  way["highway"~"motorway|trunk|primary|secondary"]({bbox});
)->.rd;
.rd out count;
(
  way["highway"~"path|footway|bridleway"]({bbox});
)->.tr;
.tr out count;
"""
    for att in range(3):
        url = OVERPASS_URLS[(idx_i + att) % len(OVERPASS_URLS)]
        try:
            r = s.post(url, data={"data": ql}, timeout=(8, 25))
            if r.status_code == 200 and r.text.strip().startswith("{"):
                elems = r.json().get("elements", [])
                counts = [int((e.get("tags") or {}).get("total", 0)) for e in elems if e.get("type") == "count"]
                if len(counts) == 4:
                    return pa_id, {
                        "osm_status": "ok",
                        "osm_aerialway_ways": counts[0],
                        "osm_tourism_amenities": counts[1],
                        "osm_major_road_ways": counts[2],
                        "osm_hiking_trail_ways": counts[3],
                    }
            time.sleep(2.0 * (att + 1))
        except Exception:
            time.sleep(2.0 * (att + 1))
    return pa_id, {"osm_status": "err", "osm_aerialway_ways": -1, "osm_tourism_amenities": -1, "osm_major_road_ways": -1, "osm_hiking_trail_ways": -1}

# Query all 456 Wiki-linked PAs politely (1.0s spacing / sequential keep-alive or 2 workers -> ~4-5 min; check how fast 20 run first!)
wiki_rows = core_gdf[core_gdf["has_wiki"] == True]
print(f"\n=== 2. Querying OSM Overpass Commercialization (Aerialway / Tourism / Roads / Trails) for {len(wiki_rows)} Wiki-linked PAs ===", flush=True)
t0 = time.time()
done = 0
for idx_i, (r_idx, row) in enumerate(wiki_rows.iterrows()):
    pid = row["pa_id"]
    if pid not in osm_cache:
        _, res = query_osm_commercial(pid, row["geometry"], idx_i)
        osm_cache[pid] = res
        time.sleep(0.35)
    done += 1
    if done % 30 == 0 or done == len(wiki_rows):
        ok_n = sum(1 for v in osm_cache.values() if v.get("osm_status") == "ok")
        aw_n = sum(1 for v in osm_cache.values() if v.get("osm_aerialway_ways", 0) > 0)
        print(f"  OSM Overpass: {done}/{len(wiki_rows)} | ok={ok_n} | with_cableway={aw_n} | elapsed={time.time()-t0:.1f}s", flush=True)
        with open(OSM_CACHE, "w", encoding="utf-8") as cf:
            json.dump(osm_cache, cf)

out_rows = []
for i, row in core_gdf.iterrows():
    pid = row["pa_id"]
    oc = osm_cache.get(pid, {"osm_status": "not_queried", "osm_aerialway_ways": -1, "osm_tourism_amenities": -1, "osm_major_road_ways": -1, "osm_hiking_trail_ways": -1})
    out_rows.append({
        "pa_id": pid, "qid": row["qid"], "country": row["country"],
        "subnational_gdp_pc_ppp_2015": subnat_gdp[i],
        "national_gdp_pc_ppp_2023": wb_gdp.get(str(row["country"]), np.nan),
        **oc,
    })

pd.DataFrame(out_rows).to_csv(OUT_GDP, index=False, encoding="utf-8-sig")
print(f"DONE Global GDP + OSM Commercialization -> {OUT_GDP}", flush=True)
