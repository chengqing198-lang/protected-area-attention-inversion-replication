import os, json, time, csv, requests
import pandas as pd

os.environ["GDAL_PAM_ENABLED"] = "NO"
import geopandas as gpd
from shapely.geometry import shape

OUT_DIR = str(Path(__file__).resolve().parents[1])
OSM_DIR = './external_cache/polygons/osm_geojson'
CACHE_POLY = './external_cache/polygons'
os.makedirs(OSM_DIR, exist_ok=True)

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})

# Combine US National Parks, US Refuges/Monuments/Wilderness, Canada National Parks, Europe Batch 1 & Batch 2
dfs = []
df1 = pd.read_csv(os.path.join(OUT_DIR, "wikidata_cross_continental_pa_raw.csv"))
dfs.append(df1[df1["region_group"] != "China"].copy())
for fn in ["wikidata_canada_np_raw.csv", "wikidata_europe_batch2_raw.csv"]:
    fp = os.path.join(OUT_DIR, fn)
    if os.path.exists(fp):
        dfs.append(pd.read_csv(fp))

na_eu = pd.concat(dfs, ignore_index=True)
na_eu["osm_relation_id"] = na_eu["osm_relation_id"].fillna("").astype(str).str.replace(r"\.0$", "", regex=True).str.strip()
na_eu = na_eu[na_eu["osm_relation_id"].str.isdigit()].copy()
na_eu = na_eu.drop_duplicates("qid").reset_index(drop=True)

# Prioritize: ALL US National Parks, ALL Canada National Parks, ALL Europe National Parks (Batch 1+2), plus up to 60 US Refuges/Monuments/Wilderness with en_wiki
us_np = na_eu[na_eu["region_group"] == "North_America_US"]
ca_np = na_eu[na_eu["region_group"] == "North_America_Canada"]
eu_np = na_eu[na_eu["region_group"].isin(["Europe", "Europe_Batch2"])]
us_oth = na_eu[na_eu["region_group"] == "North_America_US_Other"].head(65)
selected = pd.concat([us_np, ca_np, eu_np, us_oth], ignore_index=True).drop_duplicates("qid").reset_index(drop=True)
print(f"Fetching exact OSM polygons for {len(selected)} North America & Europe protected areas...", flush=True)
print(selected["region_group"].value_counts().to_dict(), flush=True)

rows_with_geom = []
t0 = time.time()
ok_cnt = 0
for idx, row in selected.iterrows():
    qid = row["qid"]
    oid = row["osm_relation_id"]
    gj_path = os.path.join(OSM_DIR, f"{qid}_{oid}.geojson")
    gj_data = None
    if os.path.exists(gj_path) and os.path.getsize(gj_path) > 50:
        try:
            with open(gj_path, "r", encoding="utf-8") as f:
                gj_data = json.load(f)
        except Exception:
            gj_data = None
    if gj_data is None:
        # Try polygons.openstreetmap.fr simplified (~500m) then unsimplified fallback
        for params in [
            {"id": oid, "params": "0.005000-0.001000-0.001000"},
            {"id": oid, "params": "0"},
        ]:
            try:
                r = s.get("https://polygons.openstreetmap.fr/get_geojson.py", params=params, timeout=(8, 20))
                if r.status_code == 200 and r.text.strip().startswith("{"):
                    gj_data = r.json()
                    with open(gj_path, "w", encoding="utf-8") as f:
                        json.dump(gj_data, f)
                    break
            except Exception:
                pass
            time.sleep(0.15)
    if gj_data is not None:
        try:
            geom = shape(gj_data)
            if not geom.is_valid:
                geom = geom.buffer(0)
            if not geom.is_empty and geom.geom_type in ("Polygon", "MultiPolygon"):
                gs = gpd.GeoSeries([geom], crs="EPSG:4326")
                area_km2 = float(gs.to_crs("EPSG:6933").iloc[0].area / 1e6)
                if area_km2 >= 1.0:
                    cent = geom.centroid
                    d = row.to_dict()
                    d["area_km2_poly"] = round(area_km2, 3)
                    d["lat_poly"] = round(float(cent.y), 5)
                    d["lon_poly"] = round(float(cent.x), 5)
                    d["geometry"] = geom
                    rows_with_geom.append(d)
                    ok_cnt += 1
        except Exception:
            pass
    if (idx + 1) % 30 == 0 or (idx + 1) == len(selected):
        print(f"  Progress {idx+1}/{len(selected)} | valid exact polygons={ok_cnt} | elapsed={time.time()-t0:.1f}s", flush=True)

gdf_naeu = gpd.GeoDataFrame(rows_with_geom, crs="EPSG:4326")
out_gpkg = os.path.join(CACHE_POLY, "na_eu_osm_exact_polygons.gpkg")
gdf_naeu.to_file(out_gpkg, driver="GPKG")
gdf_naeu.drop(columns="geometry").to_csv(os.path.join(OUT_DIR, "na_eu_matched_catalog.csv"), index=False, encoding="utf-8-sig")
print(f"\n=== NA/EU EXACT POLYGONS SAVED: {len(gdf_naeu)} -> {out_gpkg} ===", flush=True)
print(gdf_naeu["region_group"].value_counts().to_dict(), flush=True)
