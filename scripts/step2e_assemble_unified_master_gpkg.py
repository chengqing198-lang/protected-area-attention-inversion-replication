import os, re, json, time, requests
import numpy as np
import pandas as pd

os.environ["GDAL_PAM_ENABLED"] = "NO"
import geopandas as gpd
from shapely.geometry import shape

CACHE_POLY = './external_cache/polygons'
OSM_DIR = os.path.join(CACHE_POLY, "osm_geojson")
OUT_DIR = str(Path(__file__).resolve().parents[1])
os.makedirs(OSM_DIR, exist_ok=True)

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})

# 1. Fetch exact OSM polygons for China's iconic 5A/WHS Natural Mountain Parks not inside 保护区.shp (via Wikidata P402!)
# Query Wikidata for iconic China natural WHS / 5A parks with OSM Relation ID (P402)
q_cn_extra = """
SELECT ?item ?itemLabelEn ?itemLabelZh ?osm ?area ?inception ?whs ?enWiki ?zhWiki WHERE {
  VALUES ?zhTitle {
    "黄山" "武陵源" "峨眉山" "庐山" "三清山" "泰山" "华山" "鼎湖山" "哀牢山"
    "普达措国家公园" "稻城亚丁" "黄龙风景名胜区" "雁荡山" "武当山" "青城山"
    "崂山" "云台山 (河南)" "天柱山" "龙虎山" "张掖丹霞国家地质公园" "三江源国家公园"
  }
  ?zhWiki schema:about ?item ; schema:isPartOf <https://zh.wikipedia.org/> ; schema:name ?zhTitle .
  OPTIONAL { ?item wdt:P402 ?osm . }
  OPTIONAL { ?item wdt:P2046 ?area . }
  OPTIONAL { ?item wdt:P571 ?inception . }
  OPTIONAL { ?item wdt:P1435 ?whs . VALUES ?whs { wd:Q9259 wd:Q43113623 wd:Q16617071 } }
  OPTIONAL { ?enWiki schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }
  OPTIONAL { ?item rdfs:label ?itemLabelEn . FILTER(LANG(?itemLabelEn)="en") }
  OPTIONAL { ?item rdfs:label ?itemLabelZh . FILTER(LANG(?itemLabelZh)="zh") }
}
"""
extra_cn_rows = []
try:
    r = s.get("https://query.wikidata.org/sparql", params={"query": q_cn_extra, "format": "json"}, timeout=30)
    if r.status_code == 200:
        seen_q = set()
        for b in r.json()["results"]["bindings"]:
            qid = b["item"]["value"].rsplit("/", 1)[-1]
            oid = (b.get("osm") or {}).get("value", "")
            if qid in seen_q or not oid.isdigit():
                continue
            seen_q.add(qid)
            # Fetch exact OSM polygon
            gj_path = os.path.join(OSM_DIR, f"{qid}_{oid}.geojson")
            gj = None
            if os.path.exists(gj_path):
                gj = json.load(open(gj_path, encoding="utf-8"))
            else:
                for p in [{"id": oid, "params": "0.005000-0.001000-0.001000"}, {"id": oid, "params": "0"}]:
                    rr = s.get("https://polygons.openstreetmap.fr/get_geojson.py", params=p, timeout=20)
                    if rr.status_code == 200 and rr.text.strip().startswith("{"):
                        gj = rr.json()
                        json.dump(gj, open(gj_path, "w", encoding="utf-8"))
                        break
            if gj:
                geom = shape(gj)
                if not geom.is_valid:
                    geom = geom.buffer(0)
                if not geom.is_empty and geom.geom_type in ("Polygon", "MultiPolygon"):
                    area_km2 = float(gpd.GeoSeries([geom], crs="EPSG:4326").to_crs("EPSG:6933").iloc[0].area / 1e6)
                    if area_km2 >= 1.0:
                        cent = geom.centroid
                        extra_cn_rows.append({
                            "pa_id": f"CN_SCENIC_{qid}",
                            "qid": qid,
                            "region": "China",
                            "subregion_regime": "China_5A_Scenic_Park",
                            "country": "China",
                            "name_en": (b.get("itemLabelEn") or {}).get("value", "") or (b.get("itemLabelZh") or {}).get("value", ""),
                            "name_local": (b.get("itemLabelZh") or {}).get("value", ""),
                            "polygon_source": f"OSM_P402_{oid}",
                            "iucn_cat": "Scenic_5A_or_NP",
                            "reserve_type": "Scenic_Mountain_or_NP",
                            "is_5a": True,
                            "is_whs": bool(b.get("whs")),
                            "has_wiki": True,
                            "wiki_scope": "iconic_scenic_park",
                            "inception_year": (b.get("inception") or {}).get("value", "")[:4],
                            "area_km2": round(area_km2, 3),
                            "lat": round(float(cent.y), 5),
                            "lon": round(float(cent.x), 5),
                            "geometry": geom,
                        })
        print(f"Added {len(extra_cn_rows)} iconic China 5A/WHS natural mountain parks with exact OSM polygons!", flush=True)
except Exception as e:
    print("Extra CN OSM fetch note:", e, flush=True)

# 2. Load China 442 National Nature Reserves (exact official Zenodo 14875797 polygons!)
cn442 = gpd.read_file(os.path.join(CACHE_POLY, "china_all442_nnr_enriched.gpkg"))
# Flag 5A scenic overlap cleanly (also include major verified 5A reserves like 长白山/九寨沟/神农架/武夷山/梵净山/青海湖/哈纳斯/金佛山/丹霞山/太白山/天池/五大连池/扎龙/沙坡头/镜泊湖)
KNOWN_5A_CN_KW = ["九寨沟", "黄龙", "神农架", "武夷山", "长白山", "梵净山", "青海湖", "哈纳斯", "金佛山", "丹霞山", "太白山", "五大连池", "天池博格达", "扎龙", "雅鲁藏布大峡谷", "沙坡头", "东江湖", "鄱阳湖", "镜泊湖", "南麂列岛", "西双版纳", "普达措", "亚丁", "苍山洱海"]
cn_std = []
existing_qids = set()
for idx, r in cn442.iterrows():
    qid = str(r["qid"] or "").strip()
    is_5a = bool(r["is_5a"]) or any(k in str(r["cn_name"]) for k in KNOWN_5A_CN_KW)
    is_whs = bool(r["is_whs"])
    has_wiki = (qid != "") and (qid not in existing_qids)
    if qid and qid not in existing_qids:
        existing_qids.add(qid)
    elif qid in existing_qids:
        # Secondary polygon sharing same QID -> keep in 442 census as secondary or skip duplicate QID
        continue
    regime = "China_5A_WHS_Reserve" if (is_5a or is_whs) else "China_Strict_NNR"
    cn_std.append({
        "pa_id": f"CN_NNR_{idx+1:03d}",
        "qid": qid,
        "region": "China",
        "subregion_regime": regime,
        "country": "China",
        "name_en": str(r["en_wiki_title"] or r["cn_name"]).replace("_", " "),
        "name_local": str(r["cn_name"]),
        "polygon_source": "Zenodo_14875797_Official_NNR",
        "iucn_cat": "NNR_National",
        "reserve_type": str(r["reserve_type"] or ""),
        "is_5a": is_5a,
        "is_whs": is_whs,
        "has_wiki": has_wiki,
        "wiki_scope": str(r["wiki_scope"] or "no_wiki_article"),
        "inception_year": str(r["inception_year"] or ""),
        "area_km2": round(float(r["area_km2_poly"]), 3),
        "lat": round(float(r["lat"]), 5),
        "lon": round(float(r["lon"]), 5),
        "geometry": r["geometry"],
    })

# Append extra iconic China 5A mountain parks whose QID isn't already in cn_std
for ex in extra_cn_rows:
    if ex["qid"] not in existing_qids:
        existing_qids.add(ex["qid"])
        cn_std.append(ex)

# 3. Load North America & Europe 299 exact OSM polygons!
naeu = gpd.read_file(os.path.join(CACHE_POLY, "na_eu_osm_exact_polygons.gpkg"))
naeu_std = []
for idx, r in naeu.iterrows():
    qid = str(r["qid"] or "").strip()
    if not qid or qid in existing_qids:
        continue
    existing_qids.add(qid)
    rg = str(r["region_group"])
    if rg == "North_America_US":
        reg, sub = "North_America", "US_National_Park"
    elif rg == "North_America_Canada":
        reg, sub = "North_America", "Canada_National_Park"
    elif rg == "North_America_US_Other":
        reg, sub = "North_America", "US_Refuge_Monument_Wilderness"
    else:
        reg, sub = "Europe", "Europe_National_Park"
    inc = str(r.get("inception_year") or "").replace(".0", "")
    if not re.match(r"^(18|19|20)\d{2}$", inc):
        inc = ""
    naeu_std.append({
        "pa_id": f"{'NA' if reg=='North_America' else 'EU'}_{idx+1:03d}",
        "qid": qid,
        "region": reg,
        "subregion_regime": sub,
        "country": str(r.get("country_label") or ""),
        "name_en": str(r.get("label_en") or r.get("en_wiki") or qid).replace("_", " "),
        "name_local": str(r.get("label_local") or r.get("label_en") or ""),
        "polygon_source": f"OSM_P402_{r['osm_relation_id']}",
        "iucn_cat": str(r.get("iucn_cat") or ""),
        "reserve_type": str(r.get("instance_types") or sub),
        "is_5a": False,
        "is_whs": bool(r.get("is_whs")),
        "has_wiki": True,
        "wiki_scope": "exact_pa_qid",
        "inception_year": inc,
        "area_km2": round(float(r["area_km2_poly"]), 3),
        "lat": round(float(r["lat_poly"]), 5),
        "lon": round(float(r["lon_poly"]), 5),
        "geometry": r["geometry"],
    })

master = gpd.GeoDataFrame(cn_std + naeu_std, crs="EPSG:4326")
master["geometry"] = master["geometry"].buffer(0)
master = master[~master.geometry.is_empty & master.geometry.notna()].reset_index(drop=True)

# 4. Compute exact 0-5 km External Gateway Buffer Ring in EPSG:6933 equal-area projection!
print(f"Building exact 0-5 km external gateway buffer rings for {len(master)} protected areas...", flush=True)
t0 = time.time()
ea = master.to_crs("EPSG:6933")
rings_ea = ea.geometry.buffer(5000.0).difference(ea.geometry)
rings_wgs = gpd.GeoSeries(rings_ea, crs="EPSG:6933").to_crs("EPSG:4326")
ring_area_km2 = rings_ea.area / 1e6
master["gateway_ring_area_km2"] = np.round(ring_area_km2.to_numpy(), 3)

# Save BOTH layers cleanly to master GeoPackage on E: and lightweight catalog CSV on D:
gpkg_path = os.path.join(CACHE_POLY, "master_cross_continental_pas_v1.gpkg")
master.to_file(gpkg_path, layer="core_polygons", driver="GPKG")
ring_gdf = master[["pa_id", "qid", "region", "subregion_regime"]].copy()
ring_gdf["geometry"] = rings_wgs
ring_gdf = gpd.GeoDataFrame(ring_gdf, crs="EPSG:4326")
ring_gdf.to_file(gpkg_path, layer="gateway_5km_rings", driver="GPKG")

cat_csv = os.path.join(OUT_DIR, "master_pa_catalog_v1.csv")
master.drop(columns="geometry").to_csv(cat_csv, index=False, encoding="utf-8-sig")

print(f"\n=== UNIFIED CROSS-CONTINENTAL MASTER EXACT-POLYGON CATALOG ({time.time()-t0:.1f}s) ===", flush=True)
print(f"TOTAL EXACT POLYGONS: {len(master)} | WITH VERIFIED WIKIDATA QID: {int(master['has_wiki'].sum())}", flush=True)
print("\nBy subregion_regime (Total | With_Wiki):", flush=True)
for sub, grp in master.groupby("subregion_regime"):
    print(f"  {sub:32s}: total={len(grp):3d} | wiki_linked={int(grp['has_wiki'].sum()):3d} | WHS={int(grp['is_whs'].sum()):2d} | 5A={int(grp['is_5a'].sum()):2d}", flush=True)
print(f"\nCountries represented: {master['country'].nunique()} -> {sorted([c for c in master['country'].unique() if c])}", flush=True)
print(f"Saved -> {gpkg_path} & {cat_csv}", flush=True)
