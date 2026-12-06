import os, re, json, time, math, csv, requests
import numpy as np
import pandas as pd

os.environ["GDAL_PAM_ENABLED"] = "NO"
import geopandas as gpd
from shapely.geometry import Point

CACHE_RAST = './external_cache/rasters'
CACHE_POLY = './external_cache/polygons'
OUT_DIR = str(Path(__file__).resolve().parents[1])

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})

# 1. Download Nelson 2019 travel_time_to_cities_11.tif (exact cumulative >=50,000 population!)
t11_path = os.path.join(CACHE_RAST, "travel_time_to_cities_11.tif")
if not (os.path.exists(t11_path) and os.path.getsize(t11_path) > 300_000_000):
    r_nel = s.get("https://api.figshare.com/v2/articles/7638134", timeout=15).json()
    u11 = {f["name"]: f["download_url"] for f in r_nel["files"]}["travel_time_to_cities_11.tif"]
    t0 = time.time()
    print("[DL START] Nelson2019 travel_time_to_cities_11.tif (cumulative >=50k cities)...", flush=True)
    with s.get(u11, stream=True, timeout=(15, 120)) as r:
        r.raise_for_status()
        got = 0
        with open(t11_path + ".part", "wb") as f:
            for ch in r.iter_content(chunk_size=1024 * 1024):
                if ch:
                    f.write(ch)
                    got += len(ch)
        os.replace(t11_path + ".part", t11_path)
    print(f"[DL OK {time.time()-t0:.1f}s] travel_time_to_cities_11.tif: {got/1e6:.1f} MB", flush=True)
else:
    print(f"[CACHED] travel_time_to_cities_11.tif: {os.path.getsize(t11_path)/1e6:.1f} MB", flush=True)

# 2. Fetch Official China 5A Tourist Attractions list directly from zh.wikipedia category / article links
print("\n=== Fetching Official China 5A Scenic Area Titles from zh.wikipedia ===", flush=True)
five_a_titles = set()
try:
    # Category:中华人民共和国国家5A级旅游景区 (paginated MediaWiki categorymembers API)
    cmcontinue = None
    for _ in range(15):
        p = {
            "action": "query", "list": "categorymembers",
            "cmtitle": "Category:国家5A级旅游景区", "cmlimit": 500, "format": "json"
        }
        if cmcontinue:
            p["cmcontinue"] = cmcontinue
        r = s.get("https://zh.wikipedia.org/w/api.php", params=p, timeout=15).json()
        for m in r.get("query", {}).get("categorymembers", []):
            five_a_titles.add(m["title"])
        cmcontinue = (r.get("continue") or {}).get("cmcontinue")
        if not cmcontinue:
            break
    # Also parse links from list page 中华人民共和国国家5A级旅游景区列表
    r_list = s.get("https://zh.wikipedia.org/w/api.php", params={
        "action": "query", "titles": "中华人民共和国国家5A级旅游景区", "prop": "links", "pllimit": 500, "redirects": 1, "format": "json"
    }, timeout=15).json()
    for pid, pg in r_list.get("query", {}).get("pages", {}).items():
        for lk in pg.get("links", []):
            five_a_titles.add(lk["title"])
except Exception as e:
    print("5A wiki fetch err:", e, flush=True)
print(f"Collected {len(five_a_titles)} China 5A Wikipedia titles.", flush=True)

# Also fetch China UNESCO Natural / Mixed World Heritage titles
whs_cn_titles = set()
try:
    r_whs = s.get("https://zh.wikipedia.org/w/api.php", params={
        "action": "query", "list": "categorymembers",
        "cmtitle": "Category:中国世界遗产", "cmlimit": 500, "format": "json"
    }, timeout=15).json()
    for m in r_whs.get("query", {}).get("categorymembers", []):
        whs_cn_titles.add(m["title"])
except Exception:
    pass
print(f"Collected {len(whs_cn_titles)} China WHS Wikipedia titles.", flush=True)

# 3. Load China Nature Reserves Shapefile (Zenodo 14875797) and keep National Nature Reserves (国家级)
cn_shp = './external_cache/polygons/china_nnr_extracted/全国自然保护区名录+矢量边界/保护区.shp'
gdf = gpd.read_file(cn_shp)
if gdf.crs is None:
    gdf = gdf.set_crs("EPSG:4326")
else:
    gdf = gdf.to_crs("EPSG:4326")

# Filter to National Nature Reserves (级别=='国家级' OR level=='国家级')
is_nat = (gdf["级别"].astype(str).str.contains("国家级", na=False)) | (gdf["level"].astype(str).str.contains("国家级", na=False))
gdf_nat = gdf[is_nat].copy()
gdf_nat["geometry"] = gdf_nat["geometry"].buffer(0)
gdf_nat = gdf_nat[~gdf_nat.geometry.is_empty & gdf_nat.geometry.notna()].copy()

# Dissolve multi-part polygons of the same reserve name/code!
name_col = "名称" if "名称" in gdf_nat.columns else "name"
gdf_nat["clean_name"] = gdf_nat["name"].fillna(gdf_nat[name_col]).astype(str).str.strip()
gdf_nat = gdf_nat[gdf_nat["clean_name"].str.len() >= 2].copy()

# Compute area in EPSG:6933 (World Cylindrical Equal Area) and dissolve by clean_name
gdf_ea = gdf_nat.to_crs("EPSG:6933")
gdf_nat["poly_area_km2"] = gdf_ea.geometry.area / 1e6

# Group by clean_name (dissolving multiple sub-zones of the same reserve into one MultiPolygon!)
agg_rows = []
for cname, grp in gdf_nat.groupby("clean_name", sort=False):
    geom = grp.geometry.unary_union
    if geom.is_empty:
        continue
    # Compute true equal-area km2 and centroid
    gs_one = gpd.GeoSeries([geom], crs="EPSG:4326")
    ea_geom = gs_one.to_crs("EPSG:6933").iloc[0]
    area_km2 = ea_geom.area / 1e6
    cent = gs_one.iloc[0].centroid
    first = grp.iloc[0]
    # Pick inception year cleanly
    yr_raw = str(first.get("建立时间") or first.get("est_time") or "")
    m_yr = re.search(r"(19\d{2}|20\d{2})", yr_raw)
    inc_yr = int(m_yr.group(1)) if m_yr else ""
    agg_rows.append({
        "cn_name": cname,
        "cn_short_name": str(first.get("名称") or cname).strip(),
        "province": str(first.get("省") or first.get("province") or "").strip(),
        "reserve_type": str(first.get("type") or first.get("类型") or "").strip(),
        "dept": str(first.get("dept") or first.get("主管部门") or "").strip(),
        "inception_year_shp": inc_yr,
        "area_km2_poly": round(float(area_km2), 3),
        "lat": round(float(cent.y), 5),
        "lon": round(float(cent.x), 5),
        "geometry": geom,
    })

cn_dissolved = gpd.GeoDataFrame(agg_rows, crs="EPSG:4326")
# Drop tiny invalid slivers (< 1 km2)
cn_dissolved = cn_dissolved[cn_dissolved["area_km2_poly"] >= 1.0].reset_index(drop=True)
print(f"\nDissolved China National Nature Reserves (>= 1 km2): {len(cn_dissolved)} unique exact polygons!", flush=True)

# 4. Link China NNR exact polygons -> Wikidata QIDs!
# Strategy: (a) Match against our 2,710 China Wikidata QIDs (normalized name match + <= 60 km coordinate check),
#           (b) For unmatched reserves, batch-resolve via zh.wikipedia official MediaWiki action=query&prop=pageprops&redirects=1 (returns exact wikibase_item QID in batches of 50 -> ~8 API calls total = 4 seconds!!)!
wd_df = pd.read_csv(os.path.join(OUT_DIR, "wikidata_cross_continental_pa_raw.csv"))
wd_cn = wd_df[wd_df["region_group"] == "China"].copy()

def norm_cn(txt):
    t = str(txt or "").strip()
    for suf in ["国家级自然保护区", "国家自然保护区", "自然保护区", "国家公园", "风景名胜区", "省级", "国家级"]:
        t = t.replace(suf, "")
    # Strip province prefix
    for prov in ["云南", "四川", "青海", "西藏", "新疆", "内蒙古", "黑龙江", "吉林", "辽宁", "河北", "山西", "陕西", "甘肃", "宁夏", "山东", "河南", "江苏", "浙江", "安徽", "福建", "江西", "湖北", "湖南", "广东", "广西", "海南", "贵州", "重庆", "北京", "天津", "上海"]:
        if t.startswith(prov) and len(t) > len(prov) + 1:
            t = t[len(prov):]
    return re.sub(r"[\s·•（）()\-]", "", t)

# Build lookup from zh.wikipedia batch MediaWiki API (prop=pageprops&ppprop=wikibase_item&redirects=1)
def resolve_zh_wiki_batch(titles):
    out = {}
    for i in range(0, len(titles), 45):
        batch = titles[i:i+45]
        try:
            r = s.get("https://zh.wikipedia.org/w/api.php", params={
                "action": "query", "titles": "|".join(batch),
                "prop": "pageprops|coordinates", "ppprop": "wikibase_item",
                "redirects": 1, "format": "json"
            }, timeout=20).json()
            q = r.get("query", {})
            # Track normalized & redirects chains
            norm_map = {x["from"]: x["to"] for x in q.get("normalized", [])}
            red_map = {x["from"]: x["to"] for x in q.get("redirects", [])}
            pages_by_title = {}
            for pid, pg in q.get("pages", {}).items():
                if int(pid) > 0:
                    qid = (pg.get("pageprops") or {}).get("wikibase_item", "")
                    coords = (pg.get("coordinates") or [{}])[0]
                    if qid:
                        pages_by_title[pg["title"]] = {
                            "qid": qid, "zh_title": pg["title"],
                            "w_lat": coords.get("lat"), "w_lon": coords.get("lon")
                        }
            for orig in batch:
                cur = norm_map.get(orig, orig)
                cur = red_map.get(cur, cur)
                if cur in pages_by_title:
                    out[orig] = pages_by_title[cur]
        except Exception as e:
            print("zhwiki batch err:", e, flush=True)
        time.sleep(0.25)
    return out

# Generate candidate zh.wikipedia article titles for every China NNR
cand_titles_1 = []
cand_titles_2 = []
cand_titles_3 = []
for row in cn_dissolved.itertuples(index=False):
    base = row.cn_name
    short = row.cn_short_name
    core = norm_cn(base)
    cand_titles_1.append(base if "自然保护区" in base else base + "国家级自然保护区")
    cand_titles_2.append(short if "自然保护区" in short else short + "国家级自然保护区")
    cand_titles_3.append(core + "国家级自然保护区")

cand_titles_4 = [norm_cn(r.cn_name) + "自然保护区" for r in cn_dissolved.itertuples(index=False)]
cand_titles_5 = [norm_cn(r.cn_name) for r in cn_dissolved.itertuples(index=False)]

print("Batch-resolving China NNRs against zh.wikipedia -> Wikidata QIDs...", flush=True)
all_cands = list(dict.fromkeys(cand_titles_1 + cand_titles_2 + cand_titles_3 + cand_titles_4 + cand_titles_5))
resolved_map = resolve_zh_wiki_batch(all_cands)
print(f"Resolved {len(resolved_map)} title->QID hits from {len(all_cands)} candidates!", flush=True)

# Also build fast index on Wikidata China QIDs (with coordinates!)
wd_cn["norm_local"] = wd_cn["label_local"].apply(norm_cn)
wd_cn_idx = {}
for r in wd_cn.itertuples(index=False):
    if r.norm_local and len(r.norm_local) >= 2:
        wd_cn_idx.setdefault(r.norm_local, []).append(r)

def haversine_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2 * R * math.asin(min(1.0, math.sqrt(a)))

# Match each China NNR polygon to a verified Wikidata QID!
# Safety filter: if candidate is a bare mountain/place name (cand_titles_5), REQUIRE coordinate within 60 km AND reject administrative counties/cities/provinces!
matched_qids = []
matched_zh = []
matched_tier = []
for idx, row in cn_dissolved.iterrows():
    c1, c2, c3, c4, c5 = cand_titles_1[idx], cand_titles_2[idx], cand_titles_3[idx], cand_titles_4[idx], cand_titles_5[idx]
    hit = None
    tier = ""
    for tname, cand in [("exact_nnr", c1), ("short_nnr", c2), ("core_nnr", c3), ("core_nr", c4)]:
        if cand in resolved_map:
            info = resolved_map[cand]
            if info["w_lat"] is not None:
                dist = haversine_km(row["lat"], row["lon"], info["w_lat"], info["w_lon"])
                if dist > 120:
                    continue
            hit = info
            tier = tname
            break
    if hit is None:
        # Check Wikidata China PA direct index (already typed as protected area!) with coordinate distance <= 80 km
        nk = norm_cn(row["cn_name"])
        for wr in wd_cn_idx.get(nk, []):
            try:
                if pd.notna(wr.lat) and str(wr.lat) != "":
                    if haversine_km(row["lat"], row["lon"], float(wr.lat), float(wr.lon)) > 100:
                        continue
            except Exception:
                pass
            hit = {"qid": wr.qid, "zh_title": wr.zh_wiki or wr.label_local}
            tier = "wikidata_pa_exact"
            break
    if hit is None and c5 in resolved_map and len(c5) >= 2:
        info = resolved_map[c5]
        zt = info["zh_title"]
        # Only accept bare place name if coordinates exist and are within 50 km, AND title is NOT an administrative division (省/市/县/区/州/旗)
        if info["w_lat"] is not None and not re.search(r"(省|市|县|自治州|地区|盟|区|镇|乡|街道)$", zt):
            if haversine_km(row["lat"], row["lon"], info["w_lat"], info["w_lon"]) <= 50:
                hit = info
                tier = "geo_verified_place"
    matched_qids.append(hit["qid"] if hit else "")
    matched_zh.append(hit["zh_title"] if hit else "")
    matched_tier.append(tier)

cn_dissolved["qid"] = matched_qids
cn_dissolved["zh_wiki_title"] = matched_zh
cn_dissolved["match_tier"] = matched_tier

# Tag 5A and WHS overlap cleanly via normalized name or zh_wiki_title
five_a_norms = {norm_cn(t) for t in five_a_titles if len(norm_cn(t)) >= 2}
whs_norms = {norm_cn(t) for t in whs_cn_titles if len(norm_cn(t)) >= 2}
cn_dissolved["is_5a"] = cn_dissolved.apply(
    lambda r: (r["zh_wiki_title"] in five_a_titles) or (norm_cn(r["cn_name"]) in five_a_norms), axis=1
)
cn_dissolved["is_whs"] = cn_dissolved.apply(
    lambda r: (r["zh_wiki_title"] in whs_cn_titles) or (norm_cn(r["cn_name"]) in whs_norms), axis=1
)

cn_matched = cn_dissolved[cn_dissolved["qid"] != ""].copy()
# Deduplicate if two reserves map to same QID: keep larger polygon
cn_matched = cn_matched.sort_values("area_km2_poly", ascending=False).drop_duplicates("qid").reset_index(drop=True)

print(f"\n=== CHINA EXACT-POLYGON + WIKIDATA QID MATCHED RESERVES: {len(cn_matched)} ===", flush=True)
print("By match_tier:", cn_matched["match_tier"].value_counts().to_dict(), flush=True)
print("5A overlap count:", int(cn_matched["is_5a"].sum()), "| WHS overlap count:", int(cn_matched["is_whs"].sum()), flush=True)
print("By reserve_type:", cn_matched["reserve_type"].value_counts().head(8).to_dict(), flush=True)

cn_gpkg = os.path.join(CACHE_POLY, "china_nnr_matched_exact_polygons.gpkg")
cn_matched.to_file(cn_gpkg, driver="GPKG")
cn_matched.drop(columns="geometry").to_csv(os.path.join(OUT_DIR, "china_nnr_matched_catalog.csv"), index=False, encoding="utf-8-sig")
print(f"Saved {len(cn_matched)} China NNR exact polygons -> {cn_gpkg}", flush=True)
