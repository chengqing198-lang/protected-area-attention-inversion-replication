import requests, json, re

s = requests.Session()
s.headers.update({"User-Agent": "ProtectedArea-Attention-Inversion/1.0 (mailto:research@example.org)"})

print("=== 1. Zenodo 14875797 (China Nature Reserves Vector Boundaries) ===", flush=True)
r = s.get("https://zenodo.org/api/records/14875797", timeout=15)
if r.status_code == 200:
    d = r.json()
    print("Title:", d.get("metadata", {}).get("title"), flush=True)
    print("License:", d.get("metadata", {}).get("license"), flush=True)
    for f in d.get("files", []):
        print(f"  FILE: {f['key']} ({f['size']/1e6:.2f} MB) -> {f['links']['self']}", flush=True)
else:
    print("Zenodo 14875797 HTTP", r.status_code, flush=True)

print("\n=== 2. Figshare 7638134 (Nelson 2019 Travel Time to Cities) ===", flush=True)
r2 = s.get("https://api.figshare.com/v2/articles/7638134", timeout=15)
if r2.status_code == 200:
    d2 = r2.json()
    print("Title:", d2.get("title"), "| License:", (d2.get("license") or {}).get("name"), flush=True)
    for f in d2.get("files", [])[:12]:
        print(f"  FILE: {f['name']} ({f['size']/1e6:.1f} MB) -> {f['download_url']}", flush=True)

print("\n=== 3. Figshare Search: Mu et al. 2022 Human Footprint ===", flush=True)
r3 = s.post("https://api.figshare.com/v2/articles/search", json={"search_for": "An annual global terrestrial Human Footprint dataset 2000 2018 Mu", "page_size": 5}, timeout=15)
if r3.status_code == 200:
    for art in r3.json():
        print(f"  [{art['id']}] {art['title']} | {art.get('doi')}", flush=True)
        ra = s.get(f"https://api.figshare.com/v2/articles/{art['id']}", timeout=15)
        if ra.status_code == 200:
            for f in ra.json().get("files", [])[:8]:
                print(f"    FILE: {f['name']} ({f['size']/1e6:.1f} MB) -> {f['download_url']}", flush=True)

print("\n=== 4. Zenodo Search: Kummu Gridded Global GDP per capita ===", flush=True)
r4 = s.get("https://zenodo.org/api/records", params={"q": "Kummu gridded global datasets Gross Domestic Product", "size": 5}, timeout=15)
if r4.status_code == 200:
    for h in r4.json().get("hits", {}).get("hits", [])[:4]:
        print(f"  [{h['id']}] {h['metadata'].get('title')} | {h.get('doi')}", flush=True)
        for f in h.get("files", [])[:5]:
            print(f"    FILE: {f['key']} ({f['size']/1e6:.1f} MB) -> {f['links']['self']}", flush=True)

print("\n=== 5. BiodiversityMapping.org Download Links ===", flush=True)
for url in ["https://biodiversitymapping.org/index.php/download/", "https://biodiversitymapping.org/download/"]:
    try:
        rb = s.get(url, timeout=15)
        if rb.status_code == 200:
            zips = sorted(set(re.findall(r'https?://[^"\'\s<>]+\.(?:zip|tif|7z)', rb.text, re.I)))
            print(f"  {url}: found {len(zips)} archive links:", flush=True)
            for z in zips[:15]:
                print("   ", z, flush=True)
            break
    except Exception as e:
        print("  BM err:", url, e, flush=True)

print("\n=== 6. Zenodo Search: IUCN Vertebrate Richness / Biodiversity / Global Protected Areas ===", flush=True)
r6 = s.get("https://zenodo.org/api/records", params={"q": '"species richness" "GeoTIFF" OR "IUCN" mammals birds amphibians', "size": 6}, timeout=15)
if r6.status_code == 200:
    for h in r6.json().get("hits", {}).get("hits", [])[:5]:
        print(f"  [{h['id']}] {h['metadata'].get('title')} | {h.get('doi')}", flush=True)
