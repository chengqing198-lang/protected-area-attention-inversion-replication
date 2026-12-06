"""Step 3b2: Politely repair ALL Wikimedia API 429/timeout zero entries (months==0) in pv_cache
and rebuild 02_raw_public_metrics/pa_multilingual_attention_456.csv with zero rate-limit corruption."""
import os, json, time, threading, urllib.parse, requests
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed

CAT_CSV = str(Path(__file__).resolve().parents[1])
OUT_CSV = str(Path(__file__).resolve().parents[1])
CACHE_JSON = './external_cache/api_cache/wikimedia_sitelinks_and_pv_cache.json'

HEADERS = {"User-Agent": "ProtectedArea-Attention-Inversion/1.1 (https://orcid.org/0009-0005-4884-3861; academic-research)"}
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

# Fetch sitelinks + metadata from Wikidata (10 fast batch calls ~3s)
sitelink_map = {}
extra_meta = {}
for i in range(0, len(qids), 45):
    batch = qids[i:i+45]
    for att in range(4):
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
                            inc = tval.lstrip("+")[:4]; break
                    wdpa = ""
                    for c in claims.get("P809", []):
                        wval = c.get("mainsnak", {}).get("datavalue", {}).get("value", "")
                        if wval:
                            wdpa = str(wval); break
                    extra_meta[qid] = {"wd_inception_year": inc, "wd_wdpa_id": wdpa}
                break
        except Exception:
            time.sleep(1.5 * (att + 1))
    time.sleep(0.1)

pv_cache = json.load(open(CACHE_JSON, "r", encoding="utf-8"))

# Build required article list and find ALL entries that are missing OR have months==0 (suspected 429!)
pa_lang_sets = {}
to_repair = []
seen = set()
for row in wiki_df.itertuples(index=False):
    qid = str(row.qid)
    c = str(row.country)
    local_lc = COUNTRY_LOCAL_LANG.get(c, "en")
    allowed = set(GLOBAL_CORE_LANGS) | {local_lc}
    if local_lc == "no": allowed.add("nb")
    if c in ("Canada", "Switzerland"): allowed.update({"fr", "it", "de"})
    if c == "Spain": allowed.add("ca")
    pa_lang_sets[qid] = allowed
    for lc, title in sitelink_map.get(qid, {}).items():
        if lc in allowed:
            k = f"{lc}:{title}"
            cur = pv_cache.get(k)
            if k not in seen and (cur is None or (cur.get("months", 0) == 0 and cur.get("status") != "404_confirmed")):
                seen.add(k)
                to_repair.append((lc, title))

print(f"Wikimedia 429 repair: total cached={len(pv_cache)} | needing repair (months==0 or missing)={len(to_repair)}", flush=True)

tls = threading.local()
def get_sess():
    if not hasattr(tls, "s"):
        sess = requests.Session()
        sess.headers.update(HEADERS)
        tls.s = sess
    return tls.s

def fetch_polite(lang, title):
    key = f"{lang}:{title}"
    enc = urllib.parse.quote(title.replace(" ", "_"), safe="")
    url = f"https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/{lang}.wikipedia/all-access/user/{enc}/monthly/20190101/20251231"
    sess = get_sess()
    for att in range(6):
        try:
            time.sleep(0.08)
            r = sess.get(url, timeout=(8, 20))
            if r.status_code == 200:
                items = r.json().get("items", [])
                v_all = v_19 = v_20_22 = v_23_25 = 0
                for it in items:
                    yr = int(it["timestamp"][:4])
                    vw = int(it.get("views", 0))
                    v_all += vw
                    if yr == 2019: v_19 += vw
                    elif 2020 <= yr <= 2022: v_20_22 += vw
                    elif 2023 <= yr <= 2025: v_23_25 += vw
                return key, {"all": v_all, "y19": v_19, "y20_22": v_20_22, "y23_25": v_23_25, "months": len(items), "status": "ok"}
            if r.status_code == 404:
                return key, {"all": 0, "y19": 0, "y20_22": 0, "y23_25": 0, "months": 0, "status": "404_confirmed"}
            if r.status_code == 429:
                ra = float(r.headers.get("Retry-After", 3.0 * (att + 1)))
                time.sleep(min(25.0, max(2.0, ra)))
            elif r.status_code in (500, 502, 503, 504):
                time.sleep(2.0 * (att + 1))
        except Exception:
            time.sleep(1.5 * (att + 1))
    return key, {"all": 0, "y19": 0, "y20_22": 0, "y23_25": 0, "months": 0, "status": "err_exhausted"}

t0 = time.time()
done = 0
recovered = 0
with ThreadPoolExecutor(max_workers=4) as ex:
    futs = [ex.submit(fetch_polite, lc, tt) for lc, tt in to_repair]
    for fut in as_completed(futs):
        k, res = fut.result()
        pv_cache[k] = res
        if res.get("all", 0) > 0:
            recovered += 1
        done += 1
        if done % 100 == 0 or done == len(to_repair):
            print(f"  repaired {done}/{len(to_repair)} | recovered_positive={recovered} | elapsed={time.time()-t0:.1f}s", flush=True)
            with open(CACHE_JSON, "w", encoding="utf-8") as cf:
                json.dump(pv_cache, cf)

with open(CACHE_JSON, "w", encoding="utf-8") as cf:
    json.dump(pv_cache, cf)

# Rebuild pa_multilingual_attention_456.csv cleanly!
out_rows = []
for row in wiki_df.itertuples(index=False):
    qid = str(row.qid)
    langs = sitelink_map.get(qid, {})
    allowed = pa_lang_sets[qid]
    local_lc = COUNTRY_LOCAL_LANG.get(str(row.country), "en")
    v_all = v_2325 = v_19 = v_covid = 0
    v_en_2325 = v_zh_2325 = v_local_2325 = v_non_en_2325 = 0
    v_en_1925 = v_zh_1925 = 0
    n_agg = 0
    for lc, title in langs.items():
        if lc not in allowed:
            continue
        rec = pv_cache.get(f"{lc}:{title}", {})
        if not rec:
            continue
        n_agg += 1
        a = int(rec.get("all", 0))
        y19 = int(rec.get("y19", 0))
        yc = int(rec.get("y20_22", 0))
        y23 = int(rec.get("y23_25", 0))
        v_all += a; v_19 += y19; v_covid += yc; v_2325 += y23
        if lc == "en":
            v_en_2325 += y23; v_en_1925 += a
        else:
            v_non_en_2325 += y23
        if lc == "zh":
            v_zh_2325 += y23; v_zh_1925 += a
        if lc == local_lc or (local_lc == "no" and lc == "nb"):
            v_local_2325 += y23
    em = extra_meta.get(qid, {})
    out_rows.append({
        "pa_id": row.pa_id, "qid": qid, "region": row.region,
        "subregion_regime": row.subregion_regime, "country": row.country,
        "n_wiki_langs_total": len(langs), "n_wiki_langs_aggregated": n_agg,
        "en_wiki_title": langs.get("en", ""), "zh_wiki_title": langs.get("zh", ""),
        "local_lang_code": local_lc,
        "wd_inception_year": em.get("wd_inception_year", ""),
        "wd_wdpa_id": em.get("wd_wdpa_id", ""),
        "all_lang_views_2019_2025": v_all,
        "all_lang_views_2023_2025": v_2325,
        "all_lang_views_2019_precovid": v_19,
        "all_lang_views_2020_2022_covid": v_covid,
        "en_views_2023_2025": v_en_2325,
        "zh_views_2023_2025": v_zh_2325,
        "local_lang_views_2023_2025": v_local_2325,
        "non_en_views_2023_2025": v_non_en_2325,
        "en_views_2019_2025": v_en_1925,
        "zh_views_2019_2025": v_zh_1925,
    })

out_df = pd.DataFrame(out_rows)
out_df.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
zeros_rem = (out_df["all_lang_views_2023_2025"] == 0).sum()
print(f"\n=== DONE WIKIMEDIA REPAIR -> {OUT_CSV} | n={len(out_df)} | remaining_zero_2325={zeros_rem} ===", flush=True)
print(out_df.groupby("subregion_regime")[["all_lang_views_2023_2025", "all_lang_views_2019_2025"]].median().round(1).to_string(), flush=True)
if zeros_rem > 0:
    print("Remaining 0-view PAs:", out_df[out_df["all_lang_views_2023_2025"] == 0][["pa_id", "subregion_regime", "en_wiki_title", "zh_wiki_title"]].to_string(), flush=True)
