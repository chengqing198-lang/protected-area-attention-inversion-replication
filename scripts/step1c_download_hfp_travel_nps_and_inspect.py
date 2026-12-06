import os, json, time, zipfile, requests

os.environ["GDAL_PAM_ENABLED"] = "NO"

CACHE_POLY = './external_cache/polygons'
CACHE_RAST = './external_cache/rasters'

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})

def dl(url, dest, label):
    if os.path.exists(dest) and os.path.getsize(dest) > 50000:
        print(f"[CACHED] {label}: {os.path.getsize(dest)/1e6:.1f} MB", flush=True)
        return True
    t0 = time.time()
    print(f"[DL START] {label}...", flush=True)
    with s.get(url, stream=True, timeout=(15, 120)) as r:
        r.raise_for_status()
        got = 0
        with open(dest + ".part", "wb") as f:
            for ch in r.iter_content(chunk_size=1024 * 1024):
                if ch:
                    f.write(ch)
                    got += len(ch)
        os.replace(dest + ".part", dest)
    print(f"[DL OK {time.time()-t0:.1f}s] {label}: {got/1e6:.1f} MB", flush=True)
    return True

# 1. Inspect Nelson 2019 README to pick exact >=50k cities travel time file
r_nel = s.get("https://api.figshare.com/v2/articles/7638134", timeout=15).json()
nel_map = {f["name"]: f["download_url"] for f in r_nel.get("files", [])}
if "README.txt" in nel_map:
    readme_txt = s.get(nel_map["README.txt"], timeout=15).text
    print("=== Nelson 2019 README ===", flush=True)
    print(readme_txt[:1500], flush=True)
if "Metadata_Travel time to the cities and the ports in the year 2015__V02.csv" in nel_map:
    meta_csv = s.get(nel_map["Metadata_Travel time to the cities and the ports in the year 2015__V02.csv"], timeout=15).text
    print("=== Nelson 2019 Metadata CSV ===", flush=True)
    print(meta_csv[:1500], flush=True)

# 2. Download Nelson 2019 travel_time_to_cities_3.tif (>=500k? wait, let's download travel_time_to_cities_11.tif or _6.tif based on README — actually in Nelson 2019 Table 1:
#    cities_1 = 5M-50M, cities_2 = 1M-5M, cities_3 = 500k-1M, cities_4 = 200k-500k, cities_5 = 100k-200k, cities_6 = 50k-100k, cities_7 = 20k-50k, cities_8 = 10k-20k, cities_9 = 5k-10k
#    AND Weiss et al. 2018 Nature = 50k+ cumulative (which is equivalent to min(cities_1..6), OR travel_time_to_cities_11/12 is cumulative!). Let's parse meta_csv dynamically!
target_travel_file = "travel_time_to_cities_6.tif"
for line in (meta_csv if "meta_csv" in locals() else "").splitlines():
    ll = line.lower()
    if "travel_time_to_cities_" in ll and ("50,000" in ll or "50000" in ll) and ("50,000,000" in ll or "greater" in ll or "or more" in ll or "all" in ll or "11" in ll):
        for fn in nel_map:
            if fn in line:
                target_travel_file = fn
                break
print("Selected Nelson travel time file:", target_travel_file, flush=True)
dl(nel_map[target_travel_file], os.path.join(CACHE_RAST, target_travel_file), f"Nelson2019_{target_travel_file}")
# Also download travel_time_to_cities_2.tif (1M-5M major metropolis access!) if helpful — wait, let's check what 10/11/12 are from README first; keep this fast!

# 3. Download Mu et al. Human Footprint 2024 (hfp2024.zip)
r_mu = s.get("https://api.figshare.com/v2/articles/16571064", timeout=15).json()
mu_map = {f["name"]: f["download_url"] for f in r_mu.get("files", [])}
if "hfp2024.zip" in mu_map:
    hfp_zip = os.path.join(CACHE_RAST, "hfp2024.zip")
    dl(mu_map["hfp2024.zip"], hfp_zip, "Mu_HumanFootprint_2024")
    hfp_dir = os.path.join(CACHE_RAST, "hfp2024")
    if not os.path.exists(hfp_dir):
        os.makedirs(hfp_dir, exist_ok=True)
        with zipfile.ZipFile(hfp_zip, "r") as zf:
            zf.extractall(hfp_dir)
            print("[UNZIPPED hfp2024]", zf.namelist(), flush=True)

# 4. Download Official US NPS National Parks & Monuments GeoJSON (exact federal polygons!)
nps_out = os.path.join(CACHE_POLY, "us_nps_official_boundaries.geojson")
if not os.path.exists(nps_out):
    print("[DL START] US NPS Official Polygons (National Parks + National Preserves + Monuments)...", flush=True)
    # Query in paginated chunks of 50 with geometry precision=4 (~10 m) for clean fast GeoJSON
    feats = []
    for utype in ["National Parks", "National Preserves", "National Monuments"]:
        r = s.get(
            "https://services1.arcgis.com/fBc8EJBxQRMcHlei/arcgis/rest/services/NPS_Land_Resources_Division_Boundary_and_Tract_Data_Service/FeatureServer/2/query",
            params={
                "where": f"UNIT_TYPE='{utype}'",
                "outFields": "UNIT_CODE,UNIT_NAME,UNIT_TYPE,STATE,REGION,GNIS_ID",
                "outSR": "4326",
                "geometryPrecision": "4",
                "maxAllowableOffset": "0.001",
                "f": "geojson",
            },
            timeout=60
        )
        if r.status_code == 200:
            gj = r.json()
            sub = gj.get("features", [])
            feats.extend(sub)
            print(f"  US NPS '{utype}': {len(sub)} polygon features", flush=True)
    with open(nps_out, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f)
    print(f"Saved US NPS official GeoJSON ({len(feats)} features) -> {nps_out}", flush=True)

# 5. Inspect China Nature Reserves shapefile (Zenodo 14875797) and BiodiversityMapping GeoTIFFs
import geopandas as gpd
cn_shp = './external_cache/polygons/china_nnr_extracted/全国自然保护区名录+矢量边界/保护区.shp'
gdf = gpd.read_file(cn_shp)
print("\n=== China Nature Reserves Shapefile (Zenodo 14875797) ===", flush=True)
print("Shape:", gdf.shape, "CRS:", gdf.crs, flush=True)
print("Columns:", list(gdf.columns), flush=True)
print(gdf.drop(columns="geometry").head(8).to_string(), flush=True)
for col in gdf.columns:
    if col != "geometry" and gdf[col].nunique() <= 20:
        print(f"  value_counts[{col}]:", gdf[col].value_counts(dropna=False).to_dict(), flush=True)

print("\n=== BiodiversityMapping GeoTIFF Inventory ===", flush=True)
bm_root = os.path.join(CACHE_RAST, "biodiversity_mapping")
for root, dirs, files in os.walk(bm_root):
    tifs = [fn for fn in files if fn.lower().endswith(".tif")]
    if tifs:
        print(f"  {os.path.relpath(root, bm_root)}: {tifs}", flush=True)
