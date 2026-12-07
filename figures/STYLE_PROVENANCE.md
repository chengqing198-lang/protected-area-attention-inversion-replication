# Visual Style Provenance Log (SPDX-Verified Open-License Scientific Plotting References)

All main figures for *The Inverted Attention Hierarchy of Protected Areas* are engineered as deterministic, pure-vector (`pdf.fonttype = 42`), zero-raster, 1:1 A4 print-scale (`159.2 mm` exact width, `600 DPI` RGB PNG + vector PDF) publication graphics. No generative-AI imagery, dashboard framing, gradient headers, or shadow boxes are permitted.

## Verified SPDX Open-License Inspiration Sources

*(Full offline GitHub API & Zenodo API license metadata + HEAD commit SHAs are archived in `05_figures/figure_candidates/spdx_license_receipts.json` for zero-network verification.)*

1. **`yadupokhrel/Chaudhari_Amazon_Hydropower_Nature_Sustainability`**
   - **URL**: `https://github.com/yadupokhrel/Chaudhari_Amazon_Hydropower_Nature_Sustainability`
   - **License (Verified via GitHub API)**: `CC0-1.0` (Public Domain Dedication)
   - **Journal Venue**: *Nature Sustainability* (Python Matplotlib scripts: `NatSus_Fig1.py`, `NatSus_Fig2.py`, `NatSus_Fig3.py`)
   - **Extracted Visual Grammar**: Clean multi-panel `GridSpec` layout (`1:1` print proportions), crisp `0.8–1.2 pt` polygon/axis outlines, restrained qualitative/diverging palettes without garish neon saturation, direct inline labels, and clean geographic insets without decorative frames.

2. **`chenlinwei311/waste-biomethane-ccs-siting`**
   - **URL**: `https://github.com/chenlinwei311/waste-biomethane-ccs-siting`
   - **License (Verified via GitHub API)**: `MIT`
   - **Journal Venue**: *Nature Sustainability* replication code & figure-source data (Python)
   - **Extracted Visual Grammar**: Pure `#FFFFFF` canvas, frameless legends (`frameon=False`), muted colorblind-safe spatial overlays, restrained numeric callouts, and strict visual hierarchy separating data ink from reference gridlines.

3. **`prioritizr/wdpar` (World Database on Protected Areas R interface)**
   - **URL**: `https://github.com/prioritizr/wdpar`
   - **License (Verified via GitHub API)**: `GPL-3.0`
   - **Domain**: Global protected-area spatial analysis & conservation prioritization
   - **Extracted Visual Grammar**: Equal-area projection discipline (`EPSG:6933` / Robinson / Eckert IV), clean protected-area polygon vs. external buffer comparison aesthetics, and austere conservation-science typography.

4. **Zenodo Software Record `10.5281/zenodo.20552549`** (*Comprehensive and representative conservation planning for biodiversity*)
   - **URL**: `https://zenodo.org/records/20552549`
   - **License (Verified via Zenodo API)**: `GPL-3.0`
   - **Extracted Visual Grammar**: Forest-plot dot-whisker uncertainty encoding (`95%` confidence intervals without oversized end caps), subtle zero reference lines (`0.75 pt` dashed `#6B7280`), and clean institutional facet groupings.

5. **Zenodo Software Record `10.5281/zenodo.16677581`** (*PNAS* ecology replication package)
   - **URL**: `https://zenodo.org/records/16677581`
   - **License (Verified via Zenodo API)**: `CC-BY-4.0`
   - **Extracted Visual Grammar**: Compact multi-panel comparative slopes, low-alpha (`0.16–0.20`) regression confidence bands, and direct end-of-curve annotations.

## Multi-Variant Visual Tournament Architecture (`Variant A / B / C`)

Every main figure (`Fig1`–`Fig4`) will be rendered in three genuinely distinct publication-native visual styles on the exact same frozen `04_results_tables\` CSVs, then judged visually at 1:1 A4 scale:
- **Variant A (*Econometrics / PNAS Minimalist*)**: Ultra-clean white canvas, crisp hollow/filled circle-and-diamond markers, zero vertical gridlines, thin `0.8 pt` dashed zero line, slate/navy/terracotta restraint, `(a)/(b)` panel tags.
- **Variant B (*Nature Sustainability Editorial Precision*)**: Muted colorblind-safe Okabe-Ito/editorial palette (deep teal `#1B6B63`, muted terracotta `#C45A3B`, slate blue `#3B6E9C`, warm amber `#C68B2C`, neutral slate `#64748B`), soft `alpha=0.18` CI bands, direct inline curve/bar labels replacing boxed legends, bold lowercase **`a`**, **`b`** panel tags in upper-left margin.
- **Variant C (*Spatial Conservation / People and Nature Classic*)**: Subtle light-gray facet strips (`#F3F4F6`, borderless), raincloud / half-violin + dot-interval distribution summaries, crisp outward ticks, and clean scientific units.

## Physical Print-Scale Floor (`1.000x` Zero-Scaling A4 Rule)
- Exact width: **`159.2 mm` (`6.2677 in`)** matching ISO A4 (`210 mm`) with `25.4 mm` left/right margins.
- Export: `dpi=600` RGB PNG + `pdf.fonttype=42` pure-vector PDF (zero `bbox_inches="tight"` rescaling; explicit `subplots_adjust` / `GridSpec`).
- Font ladder: Panel tags **`12.0 pt`** bold; Axis labels & subplot titles **`10.0–10.5 pt`**; Tick labels **`8.5–9.0 pt`**; Direct annotations/legends **`8.0–8.5 pt`**.

## Release v1.1.0 Typography & Order Alignment (2026-12-07)

- Unified all 4 pure-vector 159.20 mm figures to embedded TrueType Times New Roman (`pdf.fonttype = 42`, zero raster bitmaps, `#2B3236` `0.75 pt` spines) and ordered sequentially to match *Do cableways mark well-read reserves or famous landscapes in China?* (`EXHIBIT_REMAP.json`).
