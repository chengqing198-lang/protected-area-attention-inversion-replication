import os, sys, time, requests
import numpy as np
import pandas as pd

os.environ["GDAL_PAM_ENABLED"] = "NO"
os.environ["PROJ_NETWORK"] = "OFF"
os.environ["GDAL_DISABLE_READDIR_ON_OPEN"] = "EMPTY_DIR"
_env = './env'
_bin = os.path.join(_env, "Library", "bin")
os.environ["PATH"] = _bin + os.pathsep + os.environ.get("PATH", "")
if hasattr(os, "add_dll_directory"):
    os.add_dll_directory(_bin)
os.environ["PROJ_DATA"] = os.path.join(_env, "Library", "share", "proj")
os.environ["GDAL_DATA"] = os.path.join(_env, "Library", "share", "gdal")

import geopandas as gpd
from osgeo import gdal
gdal.UseExceptions()

URL = "https://zenodo.org/api/records/13943886/files/rast_adm2_gdp_perCapita_1990_2022.tif/content"
DEST = './external_cache/rasters/kummu2025_rast_adm2_gdp_perCapita_1990_2022.tif'
GPKG = './external_cache/polygons/master_cross_continental_pas_v1.gpkg'
OUT_CSV = str(Path(__file__).resolve().parents[1])

os.makedirs(os.path.dirname(DEST), exist_ok=True)
if not (os.path.exists(DEST) and os.path.getsize(DEST) > 100_000_000):
    print(f"[DL START] {URL} -> {DEST}", flush=True)
    t0 = time.time()
    s = requests.Session()
    s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0"})
    with s.get(URL, stream=True, timeout=(20, 180)) as r:
        r.raise_for_status()
        got = 0
        with open(DEST, "wb") as fp:
            for ch in r.iter_content(chunk_size=1024 * 512):
                if ch:
                    fp.write(ch)
                    got += len(ch)
    print(f"[DL DONE] {got/1e6:.2f} MB in {time.time()-t0:.1f}s", flush=True)
else:
    print(f"[CACHE HIT] {DEST} ({os.path.getsize(DEST)/1e6:.2f} MB)", flush=True)

core_gdf = gpd.read_file(GPKG, layer="core_polygons")
gw_gdf = gpd.read_file(GPKG, layer="gateway_5km_rings")

ds = gdal.Open(DEST, gdal.GA_ReadOnly)
n_bands = ds.RasterCount
gt = ds.GetGeoTransform()  # (x0, dx, 0, y0, 0, dy)
W, H = ds.RasterXSize, ds.RasterYSize
print(f"Raster: W={W}, H={H}, bands={n_bands}, gt={gt}", flush=True)

def read_band_clean(b_idx):
    b = ds.GetRasterBand(b_idx)
    arr = b.ReadAsArray().astype(np.float64)
    nd = b.GetNoDataValue()
    if nd is not None:
        arr[arr == nd] = np.nan
    arr[arr <= 0] = np.nan
    return arr

arr_2022 = read_band_clean(n_bands)
arr_2019 = read_band_clean(max(1, n_bands - 3))
ds = None

x0, dx, _, y0, _, dy = gt
def extract_mean(geom, lon, lat, arr):
    minx, miny, maxx, maxy = geom.bounds
    c0 = int(np.floor((minx - x0) / dx))
    c1 = int(np.floor((maxx - x0) / dx))
    r0 = int(np.floor((maxy - y0) / dy))
    r1 = int(np.floor((miny - y0) / dy))
    r0i, r1i = max(0, min(r0, r1)), min(H - 1, max(r0, r1))
    c0i, c1i = max(0, min(c0, c1)), min(W - 1, max(c0, c1))
    patch = arr[r0i:r1i + 1, c0i:c1i + 1]
    vals = patch[np.isfinite(patch)]
    if len(vals) == 0:
        ci = int(round((lon - x0) / dx))
        ri = int(round((lat - y0) / dy))
        for rad in (2, 5, 10):
            p2 = arr[max(0, ri - rad):min(H, ri + rad + 1), max(0, ci - rad):min(W, ci + rad + 1)]
            vals = p2[np.isfinite(p2)]
            if len(vals) > 0:
                break
    return float(np.mean(vals)) if len(vals) > 0 else np.nan

gw_map = {r["pa_id"]: r["geometry"] for _, r in gw_gdf.iterrows()}
rows = []
for _, r in core_gdf.iterrows():
    pid = r["pa_id"]
    lon, lat = float(r["lon"]), float(r["lat"])
    g22_core = extract_mean(r["geometry"], lon, lat, arr_2022)
    g19_core = extract_mean(r["geometry"], lon, lat, arr_2019)
    gw_geom = gw_map.get(pid, r["geometry"])
    g22_gw = extract_mean(gw_geom, lon, lat, arr_2022)
    rows.append({
        "pa_id": pid,
        "country": r["country"],
        "subnational_adm2_gdp_pc_ppp_2022_core": g22_core,
        "subnational_adm2_gdp_pc_ppp_2019_core": g19_core,
        "subnational_adm2_gdp_pc_ppp_2022_gw5km": g22_gw,
    })

df = pd.DataFrame(rows)
df.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
print(f"DONE -> {OUT_CSV} | n={len(df)} | 2022 core non-null={df['subnational_adm2_gdp_pc_ppp_2022_core'].notna().sum()}/{len(df)}", flush=True)
print(df.groupby("country")["subnational_adm2_gdp_pc_ppp_2022_core"].agg(["count", "median", "min", "max"]).head(12).to_string(), flush=True)
