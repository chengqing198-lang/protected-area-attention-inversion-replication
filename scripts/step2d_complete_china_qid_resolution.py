import os, re, json, time, math, requests
import pandas as pd

os.environ["GDAL_PAM_ENABLED"] = "NO"
import geopandas as gpd
from shapely.geometry import shape

CACHE_POLY = './external_cache/polygons'
OUT_DIR = str(Path(__file__).resolve().parents[1])

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})

cn_all = gpd.read_file(os.path.join(CACHE_POLY, "china_all442_nnr_exact_polygons.gpkg"))
wd_raw = pd.read_csv(os.path.join(OUT_DIR, "wikidata_cross_continental_pa_raw.csv"))
wd_cn = wd_raw[wd_raw["region_group"] == "China"].copy()

def norm_cn(txt):
    t = str(txt or "").strip()
    for suf in ["国家级自然保护区", "国家自然保护区", "自然保护区", "国家公园", "风景名胜区", "省级", "国家级", "湿地公园", "森林公园"]:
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

# 1. Batch-resolve candidate zh.wikipedia titles -> QIDs (NO coordinate drop yet!)
def resolve_zh_titles(titles):
    out = {}
    for i in range(0, len(titles), 45):
        batch = titles[i:i+45]
        for att in range(3):
            try:
                r = s.get("https://zh.wikipedia.org/w/api.php", params={
                    "action": "query", "titles": "|".join(batch),
                    "prop": "pageprops", "ppprop": "wikibase_item",
                    "redirects": 1, "format": "json"
                }, timeout=20)
                if r.status_code == 200 and r.text.strip().startswith("{"):
                    q = r.json().get("query", {})
                    nm = {x["from"]: x["to"] for x in q.get("normalized", [])}
                    rm = {x["from"]: x["to"] for x in q.get("redirects", [])}
                    pgs = {}
                    for pid, pg in q.get("pages", {}).items():
                        if int(pid) > 0:
                            qid = (pg.get("pageprops") or {}).get("wikibase_item", "")
                            if qid:
                                pgs[pg["title"]] = {"qid": qid, "zh_title": pg["title"]}
                    for orig in batch:
                        cur = rm.get(nm.get(orig, orig), nm.get(orig, orig))
                        if cur in pgs:
                            out[orig] = pgs[cur]
                    break
            except Exception:
                pass
            time.sleep(1.0 * (att + 1))
        time.sleep(0.2)
    return out

# Also build candidate list (including simplified/core reserve + mountain/lake landscape!)
c_rows = []
all_cands = []
for r in cn_all.itertuples(index=False):
    b = str(r.cn_name)
    sh = str(r.cn_short_name)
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
            all_cands.append(t)

# Add known canonical QIDs / zh titles for famous China NNRs whose shapefile uses alternate spelling (e.g. 哈纳斯->喀纳斯, 严波也则山->年保玉则)
ALIASES = {
    "新疆哈纳斯": "喀纳斯湖",
    "四川严波也则山": "年保玉则",
    "云南西双版纳": "西双版纳国家级自然保护区",
    "青海可可西里": "可可西里",
    "青海湖": "青海湖",
    "吉林长白山": "长白山",
    "湖北神农架": "神农架林区",
    "四川九寨沟": "九寨沟风景名胜区",
    "福建武夷山": "武夷山",
    "陕西太白山": "太白山",
    "贵州梵净山": "梵净山",
    "浙江天目山": "天目山",
    "云南高黎贡山": "高黎贡山",
    "四川卧龙": "卧龙国家级自然保护区",
    "四川贡嘎山": "贡嘎山",
    "甘肃祁连山": "祁连山",
    "西藏珠穆朗玛峰": "珠穆朗玛峰国家级自然保护区",
    "西藏雅鲁藏布大峡谷": "雅鲁藏布大峡谷",
    "重庆金佛山": "金佛山",
    "广东丹霞山国家级自然保护区": "丹霞山",
    "海南尖峰岭": "尖峰岭国家森林公园",
    "海南五指山": "五指山 (海南)",
    "新疆喀纳斯": "喀纳斯湖",
    "贵州茂兰": "茂兰国家级自然保护区",
    "云南白马雪山": "白马雪山",
    "黑龙江扎龙": "扎龙国家级自然保护区",
    "云南苍山洱海": "苍山 (云南)",
    "湖南八大公山": "八大公山国家级自然保护区",
    "四川王朗": "王朗国家级自然保护区",
    "四川唐家河": "唐家河国家级自然保护区",
    "广西猫儿山": "猫儿山",
    "江西鄱阳湖": "鄱阳湖",
    "江苏盐城": "盐城国家级珍禽自然保护区",
    "黑龙江五大连池": "五大连池",
    "新疆天池博格达峰": "天山天池",
    "宁夏贺兰山": "贺兰山",
    "陕西秦岭": "秦岭",
    "四川亚丁": "稻城亚丁",
    "四川黄龙": "黄龙风景名胜区",
    "云南梅里雪山": "梅里雪山",
    "云南普达措": "普达措国家公园",
    "吉林向海": "向海国家级自然保护区",
    "内蒙古呼伦湖": "呼伦湖",
    "内蒙古达赉湖": "呼伦湖",
}
all_cands.extend(ALIASES.values())
cand_uniq = list(dict.fromkeys(all_cands))
print(f"Resolving {len(cand_uniq)} zh.wikipedia candidates...", flush=True)
zmap = resolve_zh_titles(cand_uniq)
print(f"zh.wikipedia resolved: {len(zmap)} hits", flush=True)

# 2. Fetch full Wikidata metadata (P31 instance_of, P625 coords, P1435 WHS, sitelinks count!) for ALL resolved QIDs + matched wd_cn QIDs!
wd_cn["norm_local"] = wd_cn["label_local"].apply(norm_cn)
wd_cn_idx = {}
for r in wd_cn.itertuples(index=False):
    if r.norm_local and len(r.norm_local) >= 2:
        wd_cn_idx.setdefault(r.norm_local, []).append(r)

qids_to_inspect = set(v["qid"] for v in zmap.values())
for r in cn_all.itertuples(index=False):
    for wr in wd_cn_idx.get(norm_cn(r.cn_name), []):
        qids_to_inspect.add(wr.qid)
qids_list = sorted(qids_to_inspect)
print(f"Fetching Wikidata wbgetentities (coords + P31 + all sitelinks + WHS) for {len(qids_list)} QIDs...", flush=True)

ent_meta = {}
for i in range(0, len(qids_list), 45):
    batch = qids_list[i:i+45]
    for att in range(3):
        try:
            r = s.get("https://www.wikidata.org/w/api.php", params={
                "action": "wbgetentities", "ids": "|".join(batch),
                "props": "labels|claims|sitelinks", "languages": "en|zh",
                "format": "json"
            }, timeout=25)
            if r.status_code == 200 and r.text.strip().startswith("{"):
                for qid, ent in r.json().get("entities", {}).items():
                    claims = ent.get("claims") or {}
                    p31 = {
                        c.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id", "")
                        for c in claims.get("P31", [])
                    }
                    p1435 = {
                        c.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id", "")
                        for c in claims.get("P1435", [])
                    }
                    lat_w, lon_w = None, None
                    for c in claims.get("P625", []):
                        val = c.get("mainsnak", {}).get("datavalue", {}).get("value")
                        if isinstance(val, dict) and "latitude" in val:
                            lat_w, lon_w = float(val["latitude"]), float(val["longitude"])
                            break
                    slinks = ent.get("sitelinks") or {}
                    wiki_langs = {k[:-4]: v["title"] for k, v in slinks.items() if k.endswith("wiki") and not k.startswith(("commons", "meta", "species"))}
                    lbl_en = (ent.get("labels", {}).get("en") or {}).get("value", "")
                    lbl_zh = (ent.get("labels", {}).get("zh") or {}).get("value", "")
                    ent_meta[qid] = {
                        "qid": qid, "p31": p31, "p1435": p1435,
                        "lat": lat_w, "lon": lon_w,
                        "n_wikis": len(wiki_langs),
                        "zh_title": wiki_langs.get("zh", ""),
                        "en_title": wiki_langs.get("en", ""),
                        "label_en": lbl_en, "label_zh": lbl_zh,
                        "is_whs": bool(p1435 & {"Q9259", "Q43113623", "Q16617071"}),
                        "is_5a_wd": bool(p1435 & {"Q10421521", "Q15978655"}),
                    }
                break
        except Exception:
            pass
        time.sleep(1.0 * (att + 1))
    time.sleep(0.2)

print(f"Loaded Wikidata entity metadata for {len(ent_meta)} QIDs.", flush=True)

# Prohibited administrative / human / company P31 classes (NEVER allow a county/city/province/person to represent a nature reserve!)
BAD_P31 = {
    "Q5", "Q515", "Q1615742", "Q1289426", "Q748149", "Q15284", "Q486972", "Q13410522",
    "Q10742", "Q1093829", "Q1065118", "Q1331836", "Q57362", "Q3957", "Q532",
    "Q4830453", "Q783794", "Q55488", "Q1248784", "Q16521", "Q101352", "Q4167410"
}
NATURE_P31 = {
    "Q473972", "Q179049", "Q11085513", "Q46169", "Q158454", "Q108857350",
    "Q8502", "Q46831", "Q23397", "Q166735", "Q150784", "Q4421", "Q23442",
    "Q39816", "Q4022", "Q34038", "Q12280", "Q170321", "Q11085509", "Q10873440",
    "Q10912202", "Q24017414", "Q271669", "Q35509", "Q131681", "Q207694",
    "Q570116", "Q839954", "Q22698", "Q1286517", "Q202686", "Q10421521"
}
ADMIN_TITLE_RE = re.compile(r"(省|自治区|直辖市|自治州|地级市|县级市|市辖区|自治县|市|县|旗|盟|街道|镇|乡)$")

def is_valid_nature_entity(meta, r_lat, r_lon, strict_dist_km=80):
    if not meta or meta["n_wikis"] == 0:
        return False
    # Reject human / disambiguation / administrative divisions
    if (meta["p31"] & BAD_P31) and not (meta["p31"] & NATURE_P31):
        return False
    if ADMIN_TITLE_RE.search(meta["zh_title"]) and not any(k in meta["zh_title"] for k in ["保护区", "国家公园", "风景区", "森林公园", "湿地"]):
        return False
    if meta["lat"] is not None:
        if haversine_km(r_lat, r_lon, meta["lat"], meta["lon"]) > strict_dist_km:
            return False
        return True
    # If Wikidata has no P625 coord, accept only if explicitly typed as protected area/nature OR title contains nature keyword
    if (meta["p31"] & NATURE_P31) or any(k in meta["zh_title"] for k in ["保护区", "国家公园", "风景区", "森林公园", "湿地", "山", "湖", "峡谷", "岛"]):
        return True
    return False

# Re-assign optimal verified QID for every one of the 442 China NNRs!
final_qids, final_zh, final_en, final_nwiki, final_scope, final_whs, final_5a_wd = [], [], [], [], [], [], []
for idx, row in cn_all.iterrows():
    chosen = None
    scope = "no_wiki_article"
    # 0. Check explicit verified alias first (for alternate shapefile spellings like 哈纳斯->喀纳斯湖)
    if row["cn_name"] in ALIASES and ALIASES[row["cn_name"]] in zmap:
        m = ent_meta.get(zmap[ALIASES[row["cn_name"]]]["qid"])
        if m and m["n_wikis"] > 0:
            chosen = m
            scope = "reserve_or_iconic_alias"
    # 1. Strict reserve/NP/scenic articles with live Wikipedia sitelinks
    if chosen is None:
        for tname, cand in c_rows[idx][:6]:
            if cand in zmap:
                m = ent_meta.get(zmap[cand]["qid"])
                if is_valid_nature_entity(m, row["lat"], row["lon"], strict_dist_km=120):
                    chosen = m
                    scope = tname
                    break
    # 2. Wikidata direct China PA catalog with live Wikipedia sitelinks
    if chosen is None:
        for wr in wd_cn_idx.get(norm_cn(row["cn_name"]), []):
            m = ent_meta.get(wr.qid)
            if is_valid_nature_entity(m, row["lat"], row["lon"], strict_dist_km=100):
                chosen = m
                scope = "wikidata_pa_wiki"
                break
    # 3. Geo-verified natural landscape entity (mountain/lake/forest/valley, NOT admin division!) within 65 km
    if chosen is None:
        _, cand = c_rows[idx][6]
        if cand in zmap and len(cand) >= 2:
            m = ent_meta.get(zmap[cand]["qid"])
            if is_valid_nature_entity(m, row["lat"], row["lon"], strict_dist_km=65):
                chosen = m
                scope = "landscape_entity"
    final_qids.append(chosen["qid"] if chosen else "")
    final_zh.append(chosen["zh_title"] if chosen else "")
    final_en.append(chosen["en_title"] if chosen else "")
    final_nwiki.append(chosen["n_wikis"] if chosen else 0)
    final_scope.append(scope)
    final_whs.append(bool(chosen["is_whs"]) if chosen else False)
    final_5a_wd.append(bool(chosen["is_5a_wd"]) if chosen else False)

cn_all["qid"] = final_qids
cn_all["zh_wiki_title"] = final_zh
cn_all["en_wiki_title"] = final_en
cn_all["n_wiki_langs"] = final_nwiki
cn_all["wiki_scope"] = final_scope
cn_all["is_whs"] = final_whs
cn_all["is_5a"] = cn_all["is_5a"].astype(bool) | pd.Series(final_5a_wd)

# Also tag known China UNESCO Natural / Mixed WHS reserves cleanly by canonical name if P1435 missed
WHS_CN_KW = ["九寨沟", "黄龙", "武陵源", "张家界", "三江并流", "高黎贡山", "白马雪山", "卧龙", "武夷山", "神农架", "梵净山", "可可西里", "丹霞山", "金佛山", "茂兰", "托木尔峰", "天山", "西天山", "盐城", "长白山", "巴丹吉林", "珠穆朗玛"]
cn_all["is_whs"] = cn_all["is_whs"] | cn_all["cn_name"].apply(lambda x: any(k in str(x) for k in WHS_CN_KW))

# Save enriched 442 census AND deduplicated wiki-linked subset
cn_all.to_file(os.path.join(CACHE_POLY, "china_all442_nnr_enriched.gpkg"), driver="GPKG")
cn_all.drop(columns="geometry").to_csv(os.path.join(OUT_DIR, "china_all442_nnr_enriched.csv"), index=False, encoding="utf-8-sig")

wiki_cn = cn_all[cn_all["qid"] != ""].sort_values("area_km2_poly", ascending=False).drop_duplicates("qid")
print(f"\n=== ENRICHED CHINA 442 EXACT-POLYGON CENSUS ===", flush=True)
print(f"Total NNRs: {len(cn_all)}", flush=True)
print(f"Unique QIDs with live Wikipedia articles: {len(wiki_cn)} (invisible 0-article reserves = {(cn_all['qid']=='').sum()})", flush=True)
print("By wiki_scope:", cn_all["wiki_scope"].value_counts().to_dict(), flush=True)
print(f"5A count (in wiki-linked): {int(wiki_cn['is_5a'].sum())} | WHS count: {int(wiki_cn['is_whs'].sum())}", flush=True)
print("\nSample 15 matched iconic China reserves:")
print(wiki_cn[["cn_name", "province", "area_km2_poly", "inception_year", "qid", "zh_wiki_title", "n_wiki_langs", "is_5a", "is_whs", "wiki_scope"]].head(15).to_string(index=False), flush=True)
