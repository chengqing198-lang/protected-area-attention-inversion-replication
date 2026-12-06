import os, json, time, zipfile, subprocess, requests

CACHE_POLY = './external_cache/polygons'
CACHE_RAST = './external_cache/rasters'
os.makedirs(CACHE_POLY, exist_ok=True)
os.makedirs(CACHE_RAST, exist_ok=True)

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})

def download_file(url, dest, label):
    if os.path.exists(dest) and os.path.getsize(dest) > 10000:
        print(f"[CACHED] {label}: {dest} ({os.path.getsize(dest)/1e6:.2f} MB)", flush=True)
        return True
    t0 = time.time()
    print(f"[DL START] {label} -> {dest}", flush=True)
    try:
        with s.get(url, stream=True, timeout=(10, 60)) as r:
            r.raise_for_status()
            total = int(r.headers.get("Content-Length", 0))
            got = 0
            with open(dest + ".part", "wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 512):
                    if chunk:
                        f.write(chunk)
                        got += len(chunk)
            os.replace(dest + ".part", dest)
        print(f"[DL OK {time.time()-t0:.1f}s] {label}: {got/1e6:.2f} MB", flush=True)
        return True
    except Exception as e:
        print(f"[DL ERR] {label}: {e}", flush=True)
        return False

# 1. Check Nelson 2019 Figshare 7638134 readme / exact file mapping (which file is 50k-100k or 50k+ cities!)
r_nel = s.get("https://api.figshare.com/v2/articles/7638134", timeout=15).json()
print("Nelson 2019 description snippet:", (r_nel.get("description") or "")[:500], flush=True)
nel_files = {f["name"]: f["download_url"] for f in r_nel.get("files", [])}
print("Nelson 2019 files:", list(nel_files.keys()), flush=True)

# 2. Check Mu et al. 2022 Human Footprint Figshare 16571064
r_mu = s.get("https://api.figshare.com/v2/articles/16571064", timeout=15)
mu_url = None
if r_mu.status_code == 200:
    d_mu = r_mu.json()
    print("Mu 2022 Human Footprint:", d_mu.get("title"), "| files:", [(f["name"], round(f["size"]/1e6, 1)) for f in d_mu.get("files", [])], flush=True)
    for f in d_mu.get("files", []):
        if "2018" in f["name"] or "2020" in f["name"] or "hfp" in f["name"].lower():
            if f["name"].lower().endswith((".tif", ".zip")):
                mu_url = (f["name"], f["download_url"])

# 3. Download lightweight core open scientific datasets immediately into ./external_cache
download_file(
    "https://zenodo.org/api/records/14875797/files/List%20and%20Vector%20Boundaries%20of%20Nature%20Reserves%20in%20China.rar/content",
    os.path.join(CACHE_POLY, "china_nature_reserves_zenodo14875797.rar"),
    "China_NNR_Boundaries_Zenodo14875797"
)
download_file(
    "https://zenodo.org/api/records/14875797/files/READ%20ME.md/content",
    os.path.join(CACHE_POLY, "china_nature_reserves_README.md"),
    "China_NNR_README"
)
download_file(
    "https://biodiversitymapping.org/wp-content/uploads/2020/02/BiodiversityMapping_TIFFs_2019_03d14_revised.zip",
    os.path.join(CACHE_RAST, "BiodiversityMapping_TIFFs_2019_03d14_revised.zip"),
    "IUCN_BiodiversityMapping_Richness_2019"
)
download_file(
    "https://geodata.ucdavis.edu/climate/worldclim/2_1/base/wc2.1_2.5m_elev.zip",
    os.path.join(CACHE_RAST, "wc2.1_2.5m_elev.zip"),
    "WorldClim_2.1_Elevation_2.5m"
)
download_file(
    "https://zenodo.org/api/records/16556029/files/GDP_per_capita_PPP_1990_2015_v2.nc/content",
    os.path.join(CACHE_RAST, "GDP_per_capita_PPP_1990_2015_v2.nc"),
    "Kummu_GDP_per_capita_PPP_nc"
)
# Nelson 2019: travel_time_to_cities_3.tif = >=500k? Wait: in Nelson 2019 Scientific Data, 1=5M+, 2=1M-5M, 3=500k-1M, 4=200k-500k, 5=100k-200k, 6=50k-100k, 7=20k-50k, 9=all>=50k? Let's download travel_time_to_cities_11.tif OR check exact README/metadata first!
if "travel_time_to_cities_9.tif" in nel_files:
    # Let's download travel_time_to_cities_11.tif or _6.tif after checking description above — download travel_time_to_cities_6.tif (50k-100k) and _3.tif? Wait, let's check Nelson 2019 paper mapping: 1=5M-50M, 2=1M-5M, 3=500k-1M, 4=200k-500k, 5=100k-200k, 6=50k-100k, 7=20k-50k, 8=10k-20k, 9=5k-10k, 10=50k-50M (wait no: 11=50k+ or 12=5k+!). Let's print full Nelson description first and download the 50k+ cumulative layer cleanly!
    pass

# Extract zips we downloaded
for zname, sub in [
    ("BiodiversityMapping_TIFFs_2019_03d14_revised.zip", "biodiversity_mapping"),
    ("wc2.1_2.5m_elev.zip", "worldclim_elev"),
]:
    zp = os.path.join(CACHE_RAST, zname)
    outd = os.path.join(CACHE_RAST, sub)
    if os.path.exists(zp) and not os.path.exists(outd):
        os.makedirs(outd, exist_ok=True)
        with zipfile.ZipFile(zp, "r") as zf:
            zf.extractall(outd)
            print(f"[UNZIPPED] {zname} -> {len(zf.namelist())} files", flush=True)

# Extract China NNR .rar using Windows built-in bsdtar (tar.exe on Win11 supports .rar!) or 7z
rar_p = os.path.join(CACHE_POLY, "china_nature_reserves_zenodo14875797.rar")
cn_out = os.path.join(CACHE_POLY, "china_nnr_extracted")
os.makedirs(cn_out, exist_ok=True)
if os.path.exists(rar_p):
    res = subprocess.run(["tar.exe", "-xf", rar_p, "-C", cn_out], capture_output=True, text=True)
    print("tar.exe extract China .rar rc=", res.returncode, res.stderr[:200], flush=True)
    for root, dirs, files in os.walk(cn_out):
        for fn in files[:20]:
            print("  CN_NNR:", os.path.relpath(os.path.join(root, fn), cn_out), flush=True)

# Check US NPS official ArcGIS exact field values (UNIT_TYPE distinct)
r_nps = s.get(
    "https://services1.arcgis.com/fBc8EJBxQRMcHlei/arcgis/rest/services/NPS_Land_Resources_Division_Boundary_and_Tract_Data_Service/FeatureServer/2/query",
    params={"where": "1=1", "outFields": "UNIT_CODE,UNIT_NAME,UNIT_TYPE,STATE", "returnGeometry": "false", "resultRecordCount": 15, "f": "json"},
    timeout=15
)
if r_nps.status_code == 200:
    feats = r_nps.json().get("features", [])
    print("US NPS sample records:", [f["attributes"] for f in feats[:6]], flush=True)

print("STEP 1 DOWNLOADS COMPLETE.", flush=True)
