# The Inverted Attention Hierarchy of Protected Areas — Replication Package

Reproducible code, harmonized cross-continental protected-area panel ($N = 726$ reserves across China, North America, and Europe), econometric and robustness summary tables, verified bibliography, and 159.2 mm pure-vector figures accompanying:

> **Chenchen Wang** (2026). *The Inverted Attention Hierarchy of Protected Areas*.

## Repository Structure

- `data/catalog/` — Harmonized 726-site protected-area catalog (`master_pa_catalog_v1.csv`) and regional matching tables.
- `data/raw_metrics/` — Extracted multilingual Wikipedia pageviews (2019–2025), GBIF/iNaturalist/museum core-vs-gateway metrics, IUCN/BirdLife vertebrate range summaries, 2024 Human Footprint, motorized travel time, subnational GDP, and OpenStreetMap tourism/cableway indicators.
- `tables/` — Analysis-ready master panel (`master_cross_continental_pa_panel_726.csv`) and all eight audited empirical summary tables (`table1` through `table6`).
- `figures/` — Final 159.20 mm pure-vector ISO A4 main figures (`Fig1.pdf`–`Fig4.pdf`, zero embedded raster images, TrueType Type 42 fonts) with 600 DPI PNG previews and style provenance metadata.
- `scripts/` — Full pipeline scripts covering open-layer ingestion, multilingual Wikimedia and GBIF extraction, cross-continental econometrics (`step4_cross_continental_econometrics.py`), vector figure synthesis (`step5_render_figure_candidates.py`), and deliverable compilation (`step6_compile_deliverables.py`).
- `bibliography/` — Verified Crossref BibTeX bibliography (`references.bib`, 45/45 DOI-verified references).
- `verify_replication_package.py` & `SHA256SUMS.json` — Offline cryptographic integrity, headline-metric, and pure-vector figure verifier.

## Key Empirical Findings Audited in `tables/`

1. **Dual-truth illusion**: Across all 726 reserves, multilingual public attention correlates positively with citizen-science occurrences (GBIF $\rho = +0.759$, iNaturalist $\rho = +0.665$) and museum specimens, yet **inverts against objective IUCN threatened vertebrate richness ($\rho = -0.581$ pooled; $-0.446$ among Wiki-linked reserves)**.
2. **Institutional branding & cableway asymmetry**: Chinese reserves holding national scenic (5A) or World Heritage designations average **32.4 times** more views than unbranded strict nature reserves; core/gateway cableways strongly predict attention in China while showing null effects in North American and European national parks.
3. **Boundary pressure spillovers**: Across 706 paired reserves, the 2024 Human Footprint averages **+2.56 units higher** inside external 0–5 km gateway rings than inside protected cores (81.7% of reserves).

## Quick Offline Verification

```bash
python verify_replication_package.py
```

The script checks every SHA-256 digest in `SHA256SUMS.json`, verifies headline statistics directly against the frozen CSV tables, confirms pure-vector dimensions and zero raster images across `Fig1.pdf`–`Fig4.pdf`, and prints `ALL_REPLICATION_CHECKS_PASS`.

## External Open Datasets (Required Only for Full Upstream Raster Re-Extraction)

Set `EXTERNAL_DATA_CACHE` to a local cache directory containing the public open-license geospatial baselines (IUCN/BirdLife 10 km vertebrate richness grids, Mu et al. 2024 Human Footprint `hfp2024.tif`, Nelson et al. 2019 travel time, Kummu et al. 2025 subnational ADM2 GDP, WorldClim v2.1 elevation, and Natural Earth 1:50m boundaries). All downstream econometric analyses and table/figure verification run fully offline from `data/` and `tables/`.

## License

Released under the [MIT License](LICENSE). Copyright (c) 2026 Chenchen Wang.
