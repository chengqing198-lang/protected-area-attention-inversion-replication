import os, csv, json, time, threading, urllib.parse, requests
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed

CAT_CSV = str(Path(__file__).resolve().parents[1])
OUT_CSV = str(Path(__file__).resolve().parents[1])
CACHE_JSON = './external_cache/api_cache/wikimedia_sitelinks_and_pv_cache.json'
os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
os.makedirs(os.path.dirname(CACHE_JSON), exist_ok=True)

HEADERS = {"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"}
GLOBAL_CORE_LANGS = {"en", "zh", "de", "fr", "es", "it", "ja", "ru"}

COUNTRY_LOCAL_LANG = {
    "China": "zh", "United States": "en", "Canada": "en", "United Kingdom": "en",
    "Ireland": "en", "Germany": "de", "Austria": "de", "Switzerland": "de",
    "France": "fr", "Spain": "es", "Italy": "it", "Portugal": "pt",
    "Norway": "no", "Sweden": "sv", "Finland": "fi", "Poland": "pl",
    "Czech Republic": "cs", "Slovakia": "sk", "Slovenia": "sl", "Croatia": "hr",
    "Romania": "ro", "Greece": "el", "Latvia": "lv", "Lithuania": "lt",
}

df = pd.read_csv(CAT_CSV)
wiki_df = df[df["has_wiki"] == True].copy().reset_index(drop=True)
qids = wiki_df["qid"].astype(str).tolist()

s = requests.Session()
s.headers.update(HEADERS)

# 1. Batch-fetch ALL sitelinks + inception_year + wdpa_id from Wikidata wbgetentities
sitelink_map = {}
extra_meta = {}
for i in range(0, len(qids), 45):
    batch = qids[i:i+45]
    for att in range(3):
        try:
            r = s.get("https://www.wikidata.org/w/api.php", params={
                "action": "wbgetentities", "ids": "|".join(batch),
                "props": "sitelinks|claims", "format": "json"
            }, timeout=25)
            if r.status_code == 200 and r.text.strip().startswith("{"):
                for qid, ent in r.json().get("entities", {}).items():
                    sl = ent.get("sitelinks") or {}
                    langs = {}
                    for k, v in sl.items():
                        if k.endswith("wiki") and not k.startswith(("commons", "meta", "species", "mediawiki", "simple")):
                            langs[k[:-4]] = v["title"]
                    sitelink_map[qid] = langs
                    claims = ent.get("claims") or {}
                    inc = ""
                    for c in claims.get("P571", []):
                        tval = (c.get("mainsnak", {}).get("datavalue", {}).get("value") or {}).get("time", "")
                        if len(tval) >= 5:
                            inc = tval.lstrip("+")[:4]
                            break
                    wdpa = ""
                    for c in claims.get("P809", []):
                        wval = c.get("mainsnak", {}).get("datavalue", {}).get("value", "")
                        if wval:
                            wdpa = str(wval)
                            break
                    extra_meta[qid] = {"wd_inception_year": inc, "wd_wdpa_id": wdpa}
                break
        except Exception:
            time.sleep(1.5 * (att + 1))
    time.sleep(0.15)

pv_cache = {}
if os.path.exists(CACHE_JSON):
    try:
        pv_cache = json.load(open(CACHE_JSON, "r", encoding="utf-8"))
    except Exception:
        pv_cache = {}

# Select per-PA language set: home national language (+nb for Norway, +fr for Canada/Switzerland) + 8 global core languages (en, zh, de, fr, es, it, ja, ru)
pa_lang_sets = {}
tasks = []
seen = set()
for row in wiki_df.itertuples(index=False):
    qid = str(row.qid)
    c = str(row.country)
    local_lc = COUNTRY_LOCAL_LANG.get(c, "en")
    allowed = set(GLOBAL_CORE_LANGS) | {local_lc}
    if local_lc == "no":
        allowed.add("nb")
    if c in ("Canada", "Switzerland"):
        allowed.update({"fr", "it", "de"})
    if c == "Spain":
        allowed.add("ca")
    pa_lang_sets[qid] = allowed
    for lc, title in sitelink_map.get(qid, {}).items():
        if lc in allowed:
            k = f"{lc}:{title}"
            if k not in seen and k not in pv_cache:
                seen.add(k)
                tasks.append((lc, title))

print(f"QIDs={len(qids)} | cached={len(pv_cache)} | uncached (local + 8 global langs)={len(tasks)} | running 12 keep-alive workers...", flush=True)

tls = threading.local()
def get_sess():
    if not hasattr(tls, "s"):
        sess = requests.Session()
        sess.headers.update(HEADERS)
        tls.s = sess
    return tls.s

def fetch_one(lang, title):
    key = f"{lang}:{title}"
    enc = urllib.parse.quote(title.replace(" ", "_"), safe="")
    url = f"https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/{lang}.wikipedia/all-access/user/{enc}/monthly/20190101/20251231"
    sess = get_sess()
    for att in range(3):
        try:
            r = sess.get(url, timeout=(6, 15))
            if r.status_code == 200:
                items = r.json().get("items", [])
                v_all = v_19 = v_20_22 = v_23_25 = 0
                for it in items:
                    yr = int(it["timestamp"][:4])
                    vw = int(it.get("views", 0))
                    v_all += vw
                    if yr == 2019:
                        v_19 += vw
                    elif 2020 <= yr <= 2022:
                        v_20_22 += vw
                    elif 2023 <= yr <= 2025:
                        v_23_25 += vw
                return key, {"all": v_all, "y19": v_19, "y20_22": v_20_22, "y23_25": v_23_25, "months": len(items)}
            if r.status_code == 404:
                return key, {"all": 0, "y19": 0, "y20_22": 0, "y23_25": 0, "months": 0}
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.0 * (att + 1))
        except Exception:
            time.sleep(0.8 * (att + 1))
    return key, {"all": 0, "y19": 0, "y20_22": 0, "y23_25": 0, "months": 0}

t0 = time.time()
done = 0
with ThreadPoolExecutor(max_workers=12) as ex:
    futs = [ex.submit(fetch_one, lc, tt) for lc, tt in tasks]
    for fut in as_completed(futs):
        k, res = fut.result()
        pv_cache[k] = res
        done += 1
        if done % 250 == 0 or done == len(tasks):
            print(f"  Wikimedia keep-alive: {done}/{len(tasks)} ({time.time()-t0:.1f}s)", flush=True)
            with open(CACHE_JSON, "w", encoding="utf-8") as cf:
                json.dump(pv_cache, cf)

if tasks:
    with open(CACHE_JSON, "w", encoding="utf-8") as cf:
        json.dump(pv_cache, cf)

out_rows = []
for row in wiki_df.itertuples(index=False):
    qid = str(row.qid)
    langs = sitelink_map.get(qid, {})
    allowed = pa_lang_sets[qid]
    local_lc = COUNTRY_LOCAL_LANG.get(str(row.country), "en")
    all_19_25 = all_23_25 = all_19 = all_20_22 = 0
    en_23_25 = zh_23_25 = local_23_25 = en_19_25 = zh_19_25 = 0
    n_fetched = 0
    for lc, title in langs.items():
        if lc in allowed:
            stats = pv_cache.get(f"{lc}:{title}", {})
            all_19_25 += stats.get("all", 0)
            all_23_25 += stats.get("y23_25", 0)
            all_19 += stats.get("y19", 0)
            all_20_22 += stats.get("y20_22", 0)
            n_fetched += 1
            if lc == "en":
                en_23_25 = stats.get("y23_25", 0)
                en_19_25 = stats.get("all", 0)
            if lc == "zh":
                zh_23_25 = stats.get("y23_25", 0)
                zh_19_25 = stats.get("all", 0)
            if lc == local_lc or (local_lc == "no" and lc in ("no", "nb")):
                local_23_25 += stats.get("y23_25", 0)
    em = extra_meta.get(qid, {})
    out_rows.append({
        "pa_id": row.pa_id, "qid": qid, "region": row.region,
        "subregion_regime": row.subregion_regime, "country": row.country,
        "n_wiki_langs_total": len(langs), "n_wiki_langs_aggregated": n_fetched,
        "en_wiki_title": langs.get("en", ""), "zh_wiki_title": langs.get("zh", ""),
        "local_lang_code": local_lc,
        "wd_inception_year": em.get("wd_inception_year", ""),
        "wd_wdpa_id": em.get("wd_wdpa_id", ""),
        "all_lang_views_2019_2025": all_19_25,
        "all_lang_views_2023_2025": all_23_25,
        "all_lang_views_2019_precovid": all_19,
        "all_lang_views_2020_2022_covid": all_20_22,
        "en_views_2023_2025": en_23_25,
        "zh_views_2023_2025": zh_23_25,
        "local_lang_views_2023_2025": local_23_25,
        "non_en_views_2023_2025": max(0, all_23_25 - en_23_25),
        "en_views_2019_2025": en_19_25,
        "zh_views_2019_2025": zh_19_25,
    })

out_df = pd.DataFrame(out_rows)
out_df.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
print(f"\n=== DONE MULTILINGUAL WIKIMEDIA ATTENTION ({len(out_df)} PAs in {time.time()-t0:.1f}s) ===", flush=True)
print(out_df.groupby("subregion_regime")[["n_wiki_langs_total", "all_lang_views_2023_2025", "all_lang_views_2019_2025"]].median().to_string(), flush=True)
