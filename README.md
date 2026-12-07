# Do cableways mark well-read reserves or famous landscapes in China? — Replication Package

Reproducible analysis code, harmonized cross-continental protected-area panel ($N = 726$ sites across China, North America, and Europe), audited econometric and robustness summary tables, verified 45-reference bibliography, and unified Times New Roman 159.20 mm pure-vector figures accompanying:

> **Chenchen Wang** (2026). *Do cableways mark well-read reserves or famous landscapes in China?*
> Preprint Concept DOI: [10.5281/zenodo.24891285](https://doi.org/10.5281/zenodo.24891285) · Software Concept DOI: [10.5281/zenodo.24897990](https://doi.org/10.5281/zenodo.24897990)

## What Changed in v1.1.0 (2026-12-07)

- **Reframed manuscript & sequential exhibits**: Aligned the main text and sequential figure order (`Fig1`–`Fig4`) directly around the entity-purity disambiguation test (all-linked Chinese cableway slope `+1.753`, `N = 150`, attenuating to `+0.073`, `N = 36`, 5° spatial-block 95% CI `-1.061` to `+1.206`, `p = 0.895` under confirmed reserve-only Wikipedia articles) paired with European (`23.4%` core aerialways) and North American (`9.4%`) negative controls.
- **Publication-grade figure unification**: Upgraded all four 159.20 mm pure-vector PDFs (`Fig1.pdf`–`Fig4.pdf`, zero embedded raster bitmaps) and 600 DPI PNGs to unified TrueType Times New Roman typography (`pdf.fonttype = 42`), standardized `#2B3236` `0.75 pt` axes, and sequential reading order (`figures/EXHIBIT_REMAP.json`).
- **Frozen empirical data parity**: All 726 protected-area panel records, audited summary tables (`Tables 1–6`), and 45 Crossref-verified references remain byte-identical to `v1.0.0`.

## Repository Structure

- `data/catalog/` — Harmonized 726-site protected-area catalog (`master_pa_catalog_v1.csv`) and regional matching tables.
- `data/raw_metrics/` — Extracted multilingual Wikipedia pageviews (2019–2025), GBIF/iNaturalist/museum core-vs-gateway metrics, IUCN/BirdLife vertebrate range summaries, 2024 Human Footprint, motorized travel time, subnational GDP, and OpenStreetMap tourism/cableway indicators.
- `tables/` — Analysis-ready master panel (`master_cross_continental_pa_panel_726.csv`) and all eight audited empirical summary tables (`table1` through `table6`).
- `figures/` — Final 159.20 mm pure-vector ISO A4 main figures (`Fig1.pdf`–`Fig4.pdf`, Times New Roman TrueType, zero embedded rasters) with 600 DPI PNG previews, exhibit order map (`EXHIBIT_REMAP.json`), and style provenance.
- `scripts/` — Full pipeline scripts covering open-layer ingestion, multilingual Wikimedia and GBIF extraction, cross-continental econometrics (`step4_cross_continental_econometrics.py`), and figure synthesis.
- `bibliography/` — Verified BibTeX bibliography (`references.bib`, 45 DOIs) and Crossref resolution receipt.
- `verify_replication_package.py` & `SHA256SUMS.json` — Offline integrity verifier checking every tracked SHA-256 digest, key panel statistics, and pure-vector figure hygiene.

## Offline Verification

```bash
python verify_replication_package.py
```

Expected final line: `ALL_REPLICATION_CHECKS_PASS`.

## License

MIT License (see `LICENSE`). Underlying public datasets retain their respective upstream licenses (WDPA/Protected Planet, Wikimedia REST API, GBIF, iNaturalist, IUCN/BiodiversityMapping, OpenStreetMap ODbL, Kummu et al. GDP, Global Human Footprint).
