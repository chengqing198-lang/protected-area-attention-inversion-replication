import os, re, json, time, math, requests
import pandas as pd

os.environ["GDAL_PAM_ENABLED"] = "NO"
import geopandas as gpd

CACHE_POLY = './external_cache/polygons'
OUT_DIR = str(Path(__file__).resolve().parents[1])

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})

# Load ALL 442 dissolved China National Nature Reserves from 保护区.shp (including ones whose Wikidata PA stub had 0 sitelinks!)
cn_shp = './external_cache/polygons/china_nnr_extracted/全国自然保护区名录+矢量边界/保护区.shp'
gdf = gpd.read_file(cn_shp)
gdf = gdf.set_crs("EPSG:4326") if gdf.crs is None else gdf.to_crs("EPSG:4326")
is_nat = (gdf["级别"].astype(str).str.contains("国家级", na=False)) | (gdf["level"].astype(str).str.contains("国家级", na=False))
gdf_nat = gdf[is_nat].copy()
gdf_nat["geometry"] = gdf_nat["geometry"].buffer(0)
gdf_nat = gdf_nat[~gdf_nat.geometry.is_empty & gdf_nat.geometry.notna()].copy()
gdf_nat["clean_name"] = gdf_nat["name"].fillna(gdf_nat["保护区名称"]).astype(str).str.strip()
gdf_nat = gdf_nat[gdf_nat["clean_name"].str.len() >= 2].copy()

# Also extract establishment year properly from BOTH 始建时间 and years!
rows = []
for cname, grp in gdf_nat.groupby("clean_name", sort=False):
    geom = grp.geometry.union_all()
    if geom.is_empty:
        continue
    gs_one = gpd.GeoSeries([geom], crs="EPSG:4326")
    area_km2 = float(gs_one.to_crs("EPSG:6933").iloc[0].area / 1e6)
    if area_km2 < 1.0:
        continue
    cent = geom.centroid
    first = grp.iloc[0]
    inc_yr = ""
    for col in ["始建时间", "years"]:
        for v in grp[col].dropna().astype(str):
            m = re.search(r"(19\d{2}|20\d{2})", v)
            if m:
                inc_yr = int(m.group(1))
                break
        if inc_yr:
            break
    rows.append({
        "cn_name": cname,
        "cn_short_name": str(first.get("保护区名称") or cname).strip(),
        "province": str(first.get("province") or "").strip(),
        "reserve_type": str(first.get("type") or first.get("类型") or "").strip(),
        "dept": str(first.get("dept") or first.get("主管部门") or "").strip(),
        "inception_year": inc_yr,
        "area_km2_poly": round(area_km2, 3),
        "lat": round(float(cent.y), 5),
        "lon": round(float(cent.x), 5),
        "geometry": geom,
    })

cn_all = gpd.GeoDataFrame(rows, crs="EPSG:4326")
print(f"China National Nature Reserves (>=1 km2): {len(cn_all)} | with inception_year: {(cn_all['inception_year']!='').sum()}", flush=True)

# Check which iconic parks are already inside cn_all
for kw in ["西双版纳", "高黎贡山", "卧龙", "九寨沟", "张家界", "黄山", "武夷山", "神农架", "长白山", "三江源", "尖峰岭", "霸王岭", "五指山", "鼎湖山", "天目山", "梵净山", "太白山", "青海湖", "喀纳斯", "哈纳斯", "珠穆朗玛", "可可西里", "丹霞山", "金佛山", "哀牢山", "茂兰", "贡嘎山", "祁连山", "大熊猫", "东北虎"]:
    hits = cn_all[cn_all["cn_name"].str.contains(kw) | cn_all["cn_short_name"].str.contains(kw)]["cn_name"].tolist()
    if hits:
        print(f"  [IN SHP] {kw}: {hits[:3]}", flush=True)
    else:
        print(f"  [MISSING] {kw}", flush=True)

# Helper: batch-resolve zh.wikipedia titles -> QID + coordinates + categories (detecting 5A & WHS!)
def norm_cn(txt):
    t = str(txt or "").strip()
    for suf in ["国家级自然保护区", "国家自然保护区", "自然保护区", "国家公园", "风景名胜区", "省级", "国家级"]:
        t = t.replace(suf, "")
    for prov in ["云南", "四川", "青海", "西藏", "新疆", "内蒙古", "黑龙江", "吉林", "辽宁", "河北", "山西", "陕西", "甘肃", "宁夏", "山东", "河南", "江苏", "浙江", "安徽", "福建", "江西", "湖北", "湖南", "广东", "广西", "海南", "贵州", "重庆", "北京", "天津", "上海"]:
        if t.startswith(prov) and len(t) > len(prov) + 1:
            t = t[len(prov):]
    return re.sub(r"[\s·•（）()\-]", "", t)

def haversine_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2 * R * math.asin(min(1.0, math.sqrt(a)))

def resolve_zh_wiki_safe(titles):
    out = {}
    for i in range(0, len(titles), 40):
        batch = titles[i:i+40]
        for attempt in range(3):
            try:
                r = s.get("https://zh.wikipedia.org/w/api.php", params={
                    "action": "query", "titles": "|".join(batch),
                    "prop": "pageprops|coordinates|description",
                    "ppprop": "wikibase_item", "redirects": 1, "format": "json"
                }, timeout=20)
                if r.status_code != 200 or not r.text.strip().startswith("{"):
                    time.sleep(1.5 * (attempt + 1))
                    continue
                q = r.json().get("query", {})
                norm_map = {x["from"]: x["to"] for x in q.get("normalized", [])}
                red_map = {x["from"]: x["to"] for x in q.get("redirects", [])}
                pages = {}
                for pid, pg in q.get("pages", {}).items():
                    if int(pid) > 0:
                        qid = (pg.get("pageprops") or {}).get("wikibase_item", "")
                        coords = (pg.get("coordinates") or [{}])[0]
                        if qid:
                            pages[pg["title"]] = {
                                "qid": qid, "zh_title": pg["title"],
                                "desc": pg.get("description", ""),
                                "w_lat": coords.get("lat"), "w_lon": coords.get("lon"),
                            }
                for orig in batch:
                    cur = red_map.get(norm_map.get(orig, orig), norm_map.get(orig, orig))
                    if cur in pages:
                        out[orig] = pages[cur]
                break
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        time.sleep(0.35)
    return out

# Build candidate titles for every reserve (BOTH reserve-specific AND landscape-specific!)
c_rows = []
cand_set = []
for row in cn_all.itertuples(index=False):
    b = row.cn_name
    sh = row.cn_short_name
    core = norm_cn(b)
    cands = [
        ("exact_nnr", b if "自然保护区" in b else b + "国家级自然保护区"),
        ("short_nnr", sh if "自然保护区" in sh else sh + "国家级自然保护区"),
        ("core_nnr", core + "国家级自然保护区"),
        ("core_nr", core + "自然保护区"),
        ("core_np", core + "国家公园"),
        ("core_scenic", core + "风景名胜区"),
        ("core_landscape", core),
    ]
    c_rows.append(cands)
    for _, t in cands:
        if len(t) >= 2:
            cand_set.append(t)

cand_uniq = list(dict.fromkeys(cand_set))
print(f"\nResolving {len(cand_uniq)} zh.wikipedia candidate titles (with retry)...", flush=True)
rmap = resolve_zh_wiki_safe(cand_uniq)
print(f"Resolved {len(rmap)} valid zh.wikipedia article hits!", flush=True)

# Fetch official China 5A list & WHS list via zh.wikipedia
five_a_titles = set()
cm = None
for _ in range(10):
    r = s.get("https://zh.wikipedia.org/w/api.php", params={
        "action": "query", "list": "categorymembers",
        "cmtitle": "Category:国家5A级旅游景区", "cmlimit": 500, "format": "json",
        **({"cmcontinue": cm} if cm else {})
    }, timeout=15)
    if r.status_code == 200 and r.text.strip().startswith("{"):
        dj = r.json()
        for m in dj.get("query", {}).get("categorymembers", []):
            five_a_titles.add(m["title"])
        cm = (dj.get("continue") or {}).get("cmcontinue")
        if not cm:
            break
    else:
        break
    time.sleep(0.3)
five_a_norms = {norm_cn(t) for t in five_a_titles if len(norm_cn(t)) >= 2}

# Reject administrative divisions/non-nature articles for core_landscape matches
ADMIN_RE = re.compile(r"(省|自治区|直辖市|自治州|地级市|县级市|市辖区|市|县|区|旗|盟|街道|镇|乡|民族乡|公司|铁路|机场|人物|朝代)$")
ADMIN_DESC_RE = re.compile(r"(行政区|县级市|地级市|自治县|自治区|市辖区|街道|镇|乡|中国.*省|县$|市$|铁路|火车站|机场|姓氏|人物)")

best_qid, best_zh, best_scope, best_desc = [], [], [], []
for idx, row in cn_all.iterrows():
    chosen = None
    scope = "no_wiki_article"
    # First pass: strict reserve/NP/scenic articles (trust reserve titles with coord check <= 120 km if coord present)
    for tname, cand in c_rows[idx][:6]:
        if cand in rmap:
            info = rmap[cand]
            if info["w_lat"] is not None:
                if haversine_km(row["lat"], row["lon"], info["w_lat"], info["w_lon"]) > 120:
                    continue
            if ADMIN_RE.search(info["zh_title"]) or ADMIN_DESC_RE.search(info["desc"]):
                continue
            chosen = info
            scope = tname
            break
    # Second pass: geo-verified landscape entity (mountain/lake/forest/valley, NOT admin division!) within 60 km OR nature description!
    if chosen is None:
        _, cand = c_rows[idx][6]
        if cand in rmap and len(cand) >= 2:
            info = rmap[cand]
            zt = info["zh_title"]
            dsc = info["desc"]
            if not ADMIN_RE.search(zt) and not ADMIN_DESC_RE.search(dsc):
                ok_geo = False
                if info["w_lat"] is not None:
                    if haversine_km(row["lat"], row["lon"], info["w_lat"], info["w_lon"]) <= 60:
                        ok_geo = True
                elif any(k in dsc for k in ["山", "湖", "保护区", "公园", "湿地", "森林", "峡谷", "岛", "草原", "冰川", "峰", "岭", "河"]):
                    ok_geo = True
                if ok_geo:
                    chosen = info
                    scope = "landscape_entity"
    best_qid.append(chosen["qid"] if chosen else "")
    best_zh.append(chosen["zh_title"] if chosen else "")
    best_scope.append(scope)
    best_desc.append(chosen["desc"] if chosen else "")

cn_all["qid"] = best_qid
cn_all["zh_wiki_title"] = best_zh
cn_all["wiki_scope"] = best_scope
cn_all["wiki_desc"] = best_desc
cn_all["is_5a"] = cn_all.apply(lambda r: (r["zh_wiki_title"] in five_a_titles) or (norm_cn(r["cn_name"]) in five_a_norms), axis=1)

# Keep ALL 442 reserves in full census file, and mark deduplicated QIDs cleanly!
cn_all_out = os.path.join(CACHE_POLY, "china_all442_nnr_exact_polygons.gpkg")
cn_all.to_file(cn_all_out, driver="GPKG")
cn_all.drop(columns="geometry").to_csv(os.path.join(OUT_DIR, "china_all442_nnr_catalog.csv"), index=False, encoding="utf-8-sig")

has_wiki = cn_all[cn_all["qid"] != ""].sort_values("area_km2_poly", ascending=False).drop_duplicates("qid")
print(f"\n=== CHINA ALL-442 EXACT POLYGON CENSUS ===", flush=True)
print(f"Total NNRs (>=1 km2): {len(cn_all)}", flush=True)
print(f"Unique QIDs with live zh.wikipedia article: {len(has_wiki)} (NO-WIKI invisible reserves = {len(cn_all) - (cn_all['qid']!='').sum()})", flush=True)
print("By wiki_scope:", cn_all["wiki_scope"].value_counts().to_dict(), flush=True)
print("5A overlap among all 442:", int(cn_all["is_5a"].sum()), "| among wiki-matched:", int(has_wiki["is_5a"].sum()), flush=True)
