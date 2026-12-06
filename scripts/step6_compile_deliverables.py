"""Build the manuscript and its supplement from the archived results, offline.

The Markdown manuscript supplies the edited prose. Bibliography entries and
main tables are refreshed before all publication formats are typeset.
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import math
import os
import re
import subprocess
import sys
import zipfile
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

sys.dont_write_bytecode = True
os.environ["PROJ_NETWORK"] = "OFF"
os.environ["GDAL_PAM_ENABLED"] = "NO"
import pymupdf as fitz
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Mm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
TABLES = ROOT / "04_results_tables"
FIG = ROOT / "05_figures"
OUT = ROOT / "06_manuscript_and_si"
AUD = ROOT / "07_audit_and_replication"
PROOF = OUT / "a4_page_previews"
MD = OUT / "manuscript_attention_inversion.md"
TEX = MD.with_suffix(".tex")
BIB = OUT / "references.bib"
SI = OUT / "supplementary_information.md"
PDF = OUT / "Preprint_The_Inverted_Attention_Hierarchy_of_Protected_Areas_A4.pdf"
SUP = OUT / "Supplementary_Information_A4.pdf"
WORD = OUT / "Manuscript_The_Inverted_Attention_Hierarchy_of_Protected_Areas.docx"
TITLE = "The Inverted Attention Hierarchy of Protected Areas"
AUTHOR = "Chenchen Wang"
A4 = fitz.Rect(0, 0, 595.28, 841.89)
LEFT, RIGHT, TOP, END = 72, 523.28, 72, 769.89
WIDTH = 159.2 * 72 / 25.4
KEYS = "watson2014 butchart2015_shortfalls pringle2017_upgrading gaston2008 venter2014 balmford2015 buckley2019 chung2018 ladle2016 correia2021 mittermeier2021 roll2016 mittermeier2019 millard_wiki hughes2021 dicecco2021 davies2018_charisma jenkins2013 pimm2014 xu2019 wang2020_china_nnr callaghan2021 bowler2022_geog xu2017 huang2020_china_np li2020_giant_panda jones2018 geldmann2019 venter2016 chape2005 maxwell2020 obura2023_gbf wu2011_china_pa zhang2017_china_pa albert2018 courchamp2018 joppa2009 venter2018 mammola2020_eu jung2021 nelson2019 weiss2018 mu2022 spenceley2021 kummu2025_paper".split()
SOURCES = [
    ("S1a", "Regime distributions", "table1_regime_summary_and_tests"),
    ("S1b", "Pairwise regime comparisons", "table1b_key_pairwise_tests"),
    ("S2", "Biodiversity, infrastructure and readership correlations", "table2_dual_truth_correlations"),
    ("S3", "Joint models, regime contrasts and visibility", "table3_multivariate_ols_hurdle_and_interactions"),
    ("S4", "Allocation of explained variance", "table3b_variance_decomposition"),
    ("S5", "Core and gateway comparisons", "table4_core_vs_gateway_spillovers"),
    ("S6", "Sensitivity to period, language, taxon and sample", "table5_robustness_sensitivity_battery"),
    ("S7", "Atlas of conservation attention deficits", "table6_priority_attention_deficit_atlas"),
]


def write(path, value):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(value)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(None)
def data(code):
    stem = next(s for c, _, s in SOURCES if c == code)
    with (TABLES / (stem + ".csv")).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def one(code, **criteria):
    found = [r for r in data(code) if all(r[k] == v for k, v in criteria.items())]
    assert len(found) == 1, criteria
    return found[0]


def mdtable(rows):
    def row(values):
        return "| " + " | ".join(v.replace("|", r"\|") for v in values) + " |"
    return "\n".join([row(rows[0]), row(["---"] * len(rows[0])), *map(row, rows[1:])])


def main_tables():
    a = [["Regime", "Areas", "Linked (%)", "Views", "Threatened", "Hotels"]]
    for sample, label in [
        ("China_Strict_NNR", "China, strict reserve"), ("China_5A_WHS_Reserve", "China, 5A/WHS"),
        ("US_National_Park", "US national park"), ("US_Refuge_Monument_Wilderness", "US other protected"),
        ("Canada_National_Park", "Canada national park"), ("Europe_National_Park", "Europe national park")
    ]:
        v = one("S1a", sample=sample, metric="views_2325_zero")
        def value(metric, field):
            return float(one("S1a", sample=sample, metric=metric)[field])
        a.append([label, v["N"], f'{float(v["has_wiki_pct"]):.1f}', f'{float(v["median"]):,.0f}',
                  f'{value("iucn_threatened_mean", "median"):.2f}', f'{value("osm_core_tourism_hotel_resort","mean"):.2f}'])
    b = [["Model and comparison", "N", "Estimate", "Spatial 95% CI", "Spatial p"]]
    items = [
        ("M2 pooled, iNaturalist", "ALL_726", "M2_dual_truth", "log_core_gbif_inat_per_km2", "coefficient"),
        ("M2 pooled, threatened", "ALL_726", "M2_dual_truth", "z_iucn_threatened", "coefficient"),
        ("M2 linked, iNaturalist", "WIKI_456", "M2_dual_truth", "log_core_gbif_inat_per_km2", "coefficient"),
        ("M2 linked, threatened", "WIKI_456", "M2_dual_truth", "z_iucn_threatened", "coefficient"),
        ("M3 cableway, China − Europe", "ALL_726", "M3_has_cableway_core_or_gw5km", "China_minus_Europe_National_Park", "wald_slope_difference"),
        ("M3 cableway, China − US parks", "ALL_726", "M3_has_cableway_core_or_gw5km", "China_minus_US_National_Park", "wald_slope_difference"),
        ("M4 designation, coverage (pp)", "China_ALL_427", "M4_Stage1_Logit", "is_5a_or_whs", "average_marginal_effect"),
        ("M4 designation, readership", "China_Wiki_157", "M4_Stage2_OLS", "is_5a_or_whs", "coefficient")]
    for label, sample, model, term, effect in items:
        r = one("S3", sample=sample, model=model, term=term, effect=effect)
        mult = 100 if effect == "average_marginal_effect" else 1
        def number(key):
            return format(mult * float(r[key]), "+.1f" if mult == 100 else "+.3f").replace("-", "−")
        p = float(r["p_spatial_block"])
        b.append([label, r["N"], number("estimate"),
                  number("ci_low_spatial_block") + " to " + number("ci_high_spatial_block"),
                  f"{p:.2e}" if p < .001 else f"{p:.3f}"])
    return a, b


def references():
    catalog = json.loads((OUT / "verified_references_crossref.json").read_text("utf-8"))
    entries = [catalog[k] for k in KEYS]
    assert len({r["doi"].lower() for r in entries}) == len(entries)
    assert 40 <= len(entries) <= 48 and all(r["http_status"] == 200 for r in entries)
    return entries


def bib_authors(r):
    names = r["authors"]
    return " and ".join(names if len(names) < 5 else names[:3] + ["others"])


def reftext(r):
    authors = r["authors"]
    names = ", ".join(authors) if len(authors) <= 2 else authors[0] + " et al."
    return f'{names} ({r["year"]}). {r["title"]}. {r["journal"]}. https://doi.org/{r["doi"]}'


def update_sources():
    text = MD.read_text("utf-8").partition("\n## References\n")[0]
    for i, rows in enumerate(main_tables(), 1):
        expr = rf'(\*\*Table {i}\.[^\n]*\n\n)(?:TABLE_(?:ONE|TWO)|\|[^\n]*(?:\n\|[^\n]*)*)'
        text, n = re.subn(expr, lambda m: m[1] + mdtable(rows), text)
        assert n == 1
    refs = references()
    text = text.rstrip() + "\n\n## References\n\n" + "\n\n".join(
        f"{i}. {reftext(r)}" for i, r in enumerate(refs, 1)) + "\n"
    write(MD, text)
    bib = []
    for key, r in zip(KEYS, refs):
        bib.append("@article{" + key + ",\n  author = {" + bib_authors(r) +
                   "},\n  title = {{" + tex_escape(r["title"]) +
                   "}},\n  journal = {" + tex_escape(r["journal"]) +
                   "},\n  year = {" + str(r["year"]) + "},\n  doi = {" + r["doi"] +
                   "},\n  note = {\\url{https://doi.org/" + r["doi"] + "}}\n}")
    write(BIB, "\n\n".join(bib) + "\n")
    return text


def tex_escape(s):
    for c in "&%#_$":
        s = s.replace(c, "\\" + c)
    return s


def plain(s):
    return re.sub(r"</?sup>|\*\*", "", s)


def table_cells(s):
    return [[p.strip() for p in row.strip("|").split("|")] for row in s.splitlines() if "---" not in row]


def blocks(text):
    result = []
    refs = False
    for s in text.strip().split("\n\n"):
        if s.startswith("#"):
            level = len(s) - len(s.lstrip("#"))
            value = s[level:].strip()
            refs = value == "References"
            result.append((["", "title", "h1", "h2"][level], value))
        elif s.startswith("!["):
            result.append(("figure", int(re.search(r"Figure (\d)", s)[1])))
        elif s.startswith("|"):
            result.append(("table", table_cells(s)))
        elif s.startswith("**Figure"):
            result.append(("caption", s))
        elif s.startswith("**Table"):
            result.append(("tabletitle", plain(s)))
        elif s.startswith(("Article coverage uses", "Intervals and two-sided")):
            result.append(("note", s))
        elif refs:
            result.append(("ref", s))
        elif len(result) < 6:
            result.append(("author" if len(result) == 1 else "aff", s))
        else:
            result.append(("p", s))
    return result


def tex_inline(s):
    s = tex_escape(s)
    s = re.sub(r"<sup>(.*?)</sup>", r"\\textsuperscript{\1}", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", s)
    return re.sub(r"\[([\d, ]+)\]", lambda m: r"\cite{" + ",".join(KEYS[int(n)-1] for n in m[1].split(",")) + "}", s)


def latex(items):
    out = [r"""\documentclass[11pt,a4paper]{article}
\usepackage[margin=25.4mm]{geometry}
\usepackage{fontspec,graphicx,booktabs,tabularx,url,microtype}
\setmainfont{TeX Gyre Termes}
\usepackage[unicode,hidelinks]{hyperref}
\urlstyle{same}
\usepackage[section]{placeins}
\usepackage{caption}
\captionsetup{font=small,labelfont=bf}
\setlength{\parindent}{0pt}
\setlength{\parskip}{5pt}
\setlength{\emergencystretch}{1.5em}
\begin{document}"""]
    for k, s in items:
        if k == "ref" or (k == "h1" and s == "References"):
            continue
        if k == "title": out.append(r"{\raggedright\LARGE\bfseries " + s + r"\par}")
        elif k in ("author", "aff"): out.append((r"{\large " if k == "author" else r"{\small ") + tex_inline(s) + r"\par}")
        elif k in ("h1", "h2"):
            numbered = re.match(r"^\d+(?:\.\d+)?\.? ", s)
            heading = re.sub(r"^\d+(?:\.\d+)?\.? ", "", s)
            out.append("\\" + ("section" if k == "h1" else "subsection") + ("" if numbered else "*") + "{" + tex_inline(heading) + "}")
        elif k == "figure":
            out.append(r"\begin{figure}[htbp]\centering" + "\n" + rf"\includegraphics[width=159.2mm]{{../05_figures/Fig{s}.pdf}}")
        elif k == "caption":
            val = re.sub(r"^\*\*Figure \d+\. ", "**", s)
            out.append(r"\caption{" + tex_inline(val) + "}\n" + r"\end{figure}")
        elif k == "tabletitle":
            out.append(r"\begin{table}[htbp]\centering\small" + "\n" + r"\caption{" + tex_inline(s.split(". ",1)[1]) + "}")
        elif k == "table":
            out.append(r"\begin{tabularx}{\linewidth}{@{}X" + "r" * (len(s[0])-1) + r"@{}}\toprule")
            for i, row in enumerate(s):
                out.append(" & ".join(tex_inline(c) for c in row) + r" \\" + (r"\midrule" if i == 0 else ""))
            out.append(r"\bottomrule\end{tabularx}")
        elif k == "note":
            out.append(r"\par\smallskip{\footnotesize\raggedright " + tex_inline(s) + r"\par}\end{table}")
        else: out.append(tex_inline(s))
    out.extend([r"\bibliographystyle{unsrt}", r"\bibliography{references}", r"\end{document}"])
    write(TEX, "\n\n".join(out) + "\n")

CSS = """
* { font-family: serif; color: #181818; }
body { margin: 0; padding: 0; }
p { margin: 0 0 6pt; font-size: 10.8pt; line-height: 1.29; }
.title { font-size: 26pt; font-weight: bold; line-height: 1.08; margin: 0 0 12pt; }
.author { font-size: 13pt; margin: 0 0 8pt; }
.aff { font-size: 9pt; line-height: 1.18; margin: 0 0 3.5pt; }
.h1 { font-size: 17pt; line-height: 1.15; font-weight: bold; margin: 6pt 0 7pt; }
.h2 { font-size: 13pt; line-height: 1.16; font-weight: bold; margin: 5pt 0 6pt; }
.caption,.note,.ref { font-size: 9.3pt; line-height: 1.22; margin: 4pt 0 7pt; }
.tabletitle { font-size: 10.4pt; font-weight: bold; margin: 4pt 0 5pt; }
table { border-collapse: collapse; width: 100%; margin: 0; }
td,th { font-size: 8.8pt; line-height: 1.16; text-align: right; vertical-align: middle;
padding: 3.5pt 2pt; border-bottom: 0.45pt solid #b8b8b8; }
th { background-color: #ededeb; font-weight: bold; }
"""


def inline(s):
    s = html.escape(s).replace("&lt;sup&gt;", "<sup>").replace("&lt;/sup&gt;", "</sup>")
    return re.sub(r"\*\*(.*?)\*\*", r"<b>\1</b>", s)


def tag(kind, value):
    if kind == "table":
        rows = []
        for i, row in enumerate(value):
            t = "th" if i == 0 else "td"
            cells = []
            for j, cell in enumerate(row):
                style = ' style="text-align:left;width:36%"' if j == 0 else ""
                cells.append(f"<{t}{style}>{inline(cell)}</{t}>")
            rows.append("<tr>" + "".join(cells) + "</tr>")
        return "<table>" + "".join(rows) + "</table>"
    return f'<p class="{kind}">{inline(value)}</p>'


def frame(page, num, subtitle):
    label = TITLE if subtitle == "Preprint" else "Supplementary information"
    page.insert_text((LEFT, 48), label, fontname="tiro", fontsize=8.6, color=(.28,)*3)
    page.draw_line((LEFT, 55), (RIGHT, 55), color=(.67,)*3, width=.35)
    page.insert_textbox(fitz.Rect(LEFT, 788, RIGHT, 810), str(num), fontsize=9,
                        fontname="tiro", align=fitz.TEXT_ALIGN_RIGHT, color=(.3,)*3)


def bundle(items):
    groups = []
    pending = []
    for kind, value in items:
        pending.append((kind, value))
        if kind in ("h1", "h2", "title", "author", "aff", "tabletitle", "table", "figure"):
            continue
        groups.append(pending)
        pending = []
    if pending: groups.append(pending)
    return groups


def main_table_art(rows):
    """Set column anchors explicitly so numeric cells keep their own widths."""
    fractions = [.33,.09,.145,.155,.17,.11] if len(rows[0]) == 6 else [.36,.065,.13,.295,.15]
    widths = [WIDTH*w for w in fractions]
    wrapped = []
    for i, row in enumerate(rows):
        wrapped.append([lines_in(v, round(w-9,1), i==0) for v,w in zip(row,widths)])
    height = sum(max(map(len,row))*11+8 for row in wrapped)+1
    art = fitz.open()
    page = art.new_page(width=WIDTH,height=height)
    writer = fitz.TextWriter(page.rect)
    y=0
    for i,row in enumerate(wrapped):
        h = max(map(len,row))*11+8
        if i == 0: page.draw_rect(fitz.Rect(0,y,WIDTH,y+h),color=None,fill=(.93,)*3)
        x=0
        for j,(cell,w) in enumerate(zip(row,widths)):
            for l,v in enumerate(cell):
                left = x+4 if j==0 else x+w-4-width(v,i==0)
                writer.append((left,y+12+l*11),v,font=BOLD if i==0 else ROMAN,fontsize=TABLE_FONT)
            x+=w
        y+=h
        page.draw_line((0,y),(WIDTH,y),color=(.75,)*3,width=.4)
    writer.write_text(page)
    return art


def preprint(items):
    geometries = {}
    for i in range(1, 5):
        with fitz.open(FIG / f"Fig{i}.pdf") as source:
            assert len(source) == 1 and not source[0].get_images(full=True)
            rect = source[0].rect
            assert abs(rect.width - WIDTH) < .01
            geometries[i] = WIDTH * rect.height / rect.width
    buffer = io.BytesIO()
    writer = fitz.DocumentWriter(buffer)
    device = writer.begin_page(A4)
    page_no, y = 1, TOP
    placements = []
    table_placements = []
    for group in bundle(items):
        figure = next((value for k, value in group if k == "figure"), None)
        table = next((value for k, value in group if k == "table"), None)
        if table:
            title = next(s for k,s in group if k == "tabletitle")
            title_story = fitz.Story(tag("tabletitle",title),user_css=CSS)
            _, bounds = title_story.place(fitz.Rect(LEFT,0,RIGHT,END))
            title_height = bounds[3]
            art = main_table_art(table)
            extra = title_height + art[0].rect.height + 3
            source = "".join(tag(k,s) for k,s in group if k not in ("table","tabletitle"))
        else:
            extra = geometries.get(figure, 0) + (5 if figure else 0)
            source = "".join(tag(k,s) for k,s in group if k != "figure")
        story = fitz.Story(source, user_css=CSS)
        if y + extra + 18 < END:
            more, occupied = story.place(fitz.Rect(LEFT,y + extra,RIGHT,END))
        else:
            more, occupied = True, None
        if more or occupied[3] > END + .01:
            writer.end_page()
            device = writer.begin_page(A4)
            page_no += 1
            y = TOP
            more, occupied = story.place(fitz.Rect(LEFT,y + extra,RIGHT,END))
        assert not more and occupied[3] <= END + .01, (page_no, group[0])
        if figure:
            placements.append((page_no, figure, fitz.Rect(LEFT,y,LEFT+WIDTH,y+geometries[figure])))
        elif table:
            _, title_bounds = title_story.place(fitz.Rect(LEFT,y,RIGHT,END))
            title_story.draw(device)
            row_top = title_bounds[3]
            table_placements.append((page_no,art,fitz.Rect(LEFT,row_top,LEFT+WIDTH,row_top+art[0].rect.height)))
        story.draw(device)
        y = occupied[3]
    writer.end_page()
    writer.close()
    with fitz.open(stream=buffer.getvalue(), filetype="pdf") as doc:
        for number, art, rect in table_placements:
            doc[number-1].show_pdf_page(rect,art,0)
            art.close()
        for page_no, figure, rect in placements:
            with fitz.open(FIG / f"Fig{figure}.pdf") as source:
                doc[page_no-1].show_pdf_page(rect, source, 0)
        for i, page in enumerate(doc, 1): frame(page, i, "Preprint")
        doc.set_metadata({"title":TITLE, "author":AUTHOR, "subject":"Protected areas and conservation attention"})
        doc.subset_fonts()
        doc.save(PDF, garbage=4, deflate=True, no_new_id=True)
    return placements


def add_runs(par, s):
    for piece in re.split(r"(<sup>.*?</sup>|\*\*.*?\*\*)", s):
        if piece.startswith("<sup>"):
            par.add_run(piece[5:-6]).font.superscript = True
        elif piece.startswith("**"):
            par.add_run(piece[2:-2]).bold = True
        elif piece: par.add_run(piece)


def word_document(items):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Inches(1)
    doc.core_properties.author = doc.core_properties.last_modified_by = AUTHOR
    doc.core_properties.title = TITLE
    doc.core_properties.comments = ""
    doc.core_properties.created = doc.core_properties.modified = datetime(2026,12,6,tzinfo=timezone.utc)
    for name, size in [("Normal",11),("Title",23),("Heading 1",16),("Heading 2",13)]:
        st = doc.styles[name]
        st.font.name, st.font.size, st.font.color.rgb = "Times New Roman", Pt(size), RGBColor(24,24,24)
        for item in st.element.xpath('./w:rPr/w:rFonts'):
            for prop in ("asciiTheme","hAnsiTheme","eastAsiaTheme","cstheme"):
                item.attrib.pop(qn("w:"+prop), None)
        for border in st.element.xpath('./w:pPr/w:pBdr'):
            border.getparent().remove(border)
        st.paragraph_format.space_after = Pt(6)
    doc.styles["Normal"].paragraph_format.line_spacing = 1.12
    footer = sec.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    for kind, value in items:
        if kind == "figure":
            par = doc.add_paragraph()
            par.paragraph_format.keep_with_next = True
            par.add_run().add_picture(str(FIG / f"Fig{value}.png"), width=Mm(159.2))
            continue
        if kind == "table":
            table = doc.add_table(rows=0, cols=len(value[0]))
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            table.autofit = False
            fractions = [.31,.09,.16,.16,.16,.12] if len(value[0]) == 6 else [.34,.07,.13,.27,.19]
            for col, frac in zip(table.columns, fractions): col.width = Mm(159.2*frac)
            for i, row in enumerate(value):
                new = table.add_row()
                props = new._tr.get_or_add_trPr()
                props.append(OxmlElement("w:cantSplit"))
                if i == 0: props.append(OxmlElement("w:tblHeader"))
                for j, (cell, val) in enumerate(zip(new.cells, row)):
                    cell.width = Mm(159.2*fractions[j])
                    p = cell.paragraphs[0]
                    p.alignment = WD_ALIGN_PARAGRAPH.LEFT if j == 0 else WD_ALIGN_PARAGRAPH.RIGHT
                    p.paragraph_format.space_after = Pt(3)
                    p.paragraph_format.keep_with_next = True
                    run = p.add_run(val)
                    run.font.size, run.bold = Pt(8.7), i == 0
                    if i == 0:
                        shading = OxmlElement("w:shd")
                        shading.set(qn("w:fill"), "ECECEA")
                        cell._tc.get_or_add_tcPr().append(shading)
            continue
        style = {"title":"Title","h1":"Heading 1","h2":"Heading 2"}.get(kind, "Normal")
        p = doc.add_paragraph(style=style)
        add_runs(p, value)
        if kind in ("author","aff","note","tabletitle","caption","ref"):
            for run in p.runs:
                run.font.size = Pt({"author":13,"aff":9,"note":9,"tabletitle":10.5,"caption":9.5,"ref":10}[kind])
                if kind == "tabletitle": run.bold = True
            if kind in ("tabletitle","aff","author"): p.paragraph_format.keep_with_next = True
            p.paragraph_format.keep_together = True
    mem = io.BytesIO()
    doc.save(mem)
    # Stable ZIP member dates make the editable file byte-reproducible.
    with zipfile.ZipFile(mem) as src, zipfile.ZipFile(WORD, "w", compression=zipfile.ZIP_DEFLATED) as dest:
        for old in src.infolist():
            entry = zipfile.ZipInfo(old.filename, (2026,12,6,0,0,0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            dest.writestr(entry, src.read(old))

SI_INTRO = """# Supplementary Information

The Inverted Attention Hierarchy of Protected Areas

Chenchen Wang · ORCID 0009-0005-4884-3861

## Supplementary Methods

### Sampling frames and outcome definitions

The unit is a catalogued protected area. The full frame includes 427 Chinese reserves, 162 North American areas and 137 European parks. All 299 North American and European records were linked to Wikipedia by construction. Of 427 Chinese reserves, 157 were linked. The remaining 270 received structural zeros in the full-frame readership outcome. Three linked records with observed zeros remain eligible on the intensive margin. Thus positive-view summaries, article coverage and the linked regression sample have different denominators. A frame size describes eligible records. N and n_valid describe observed or fitted records for the stated analysis.

### Biodiversity, accessibility and the gateway comparison

Mean cell richness sums mapped terrestrial mammal, bird and amphibian components. Small-range richness uses the below-median range class supplied for each group. The term endemic in the archived fields denotes that proxy. Native-grid cell means weight selected valid pixels equally. They are not inventories of distinct species over an entire reserve. Specimens reflect collecting effort and remain a separate measure even where an archived block or figure groups them with range-derived biodiversity. The accessibility layer describes travel time to cities with at least 50,000 residents. The 2024 footprint layer measures pressure inside and immediately outside each protected polygon.

Core and ring averages use the same reserve identifier. The external ring is the five-kilometre projected buffer minus the protected core. Paired tests require data from both zones. The signed-rank test drops zero differences and retains tied midranks in its exact sign-flip distribution. A positive difference denotes higher gateway pressure. A reported ring count for human observations or iNaturalist must equal the valid outer count minus the valid core count. Seventy-one iNaturalist ring counts had invalid components despite a reported ring value. The log density ratio adds 0.01 records per square kilometre to both densities. Gateway tourism counts were available only for China.

### Ranks, tests and uncertainty

Unadjusted Spearman coefficients use midranks. Pearson correlations apply the natural logarithm of one plus each nonnegative variable. Paired percentile intervals rerank the sampled areas on each of 1,000 draws. Constant resamples do not contribute to an interval. Partial rank coefficients residualize both focal ranks against ranked area, travel time, purchasing-power-adjusted income and absolute latitude, plus an intercept. A predictor perfectly explained by the controls has no partial coefficient. The bootstrap repeats residualization within each draw.

For binary predictors the exact rank test uses the full conditional rank-sum distribution and doubles the smaller inclusive tail. Other exact tests condition on synchronized low–high attention-rank swaps, with stable ties and pairs assigned cyclically to up to 32 groups. Enumeration counts the transformations producing an absolute correlation at least as large as observed. The separate unrestricted permutation comparison uses 9,999 draws, a plus-one p value and a binomial interval for the tail probability. Its reference distribution differs from the conditional exact distribution. Pairwise regime tests report the exact Mann–Whitney statistic with ties, Welch inference and a signed Cliff delta. A positive delta means values tend to be larger in group A. Fold comparisons require a meaningful ratio scale and a positive denominator.

### Model scales, comparisons and spatial inference

M1 estimates a single focal biodiversity slope under the stated adjustment set. M2 includes log iNaturalist density, standardized threatened richness and standardized small-range richness together. In Figure 2 the standardized slopes are for display. The tables report fitted units. M3 fits separate group intercepts and slopes together with geographical controls and country intercepts. Terms containing an asterisk give within-group slopes. Terms starting with China_minus give differences in those slopes. Terms named slope_group in brackets represent group intercept contrasts. Each Wald test compares slopes within one model.

M4 reports logit coefficients and average marginal effects separately. For a binary predictor the latter averages discrete probability changes. Continuous predictors use local derivatives. Delta-method intervals propagate uncertainty from the fitted covariance. M4 then fits least squares among linked Chinese reserves, retaining observed zeros. The all-China least-squares specification combines both margins. M5 fits sixteen subsets on common complete cases. Its Shapley values average increments in R² over all 24 orderings. The four shares sum to 100% of full-model R² up to rounding. M6 fits trail and road lengths jointly, and directly contrasts their slopes.

HC3 uses squared residuals adjusted for diagonal hat values in least squares. The logit version uses adjusted scores. One-way CR1 covariance estimates use the finite-sample factors G/(G−1) and (n−1)/(n−p), where G is the number of clusters and p is the fitted rank. Spatial clusters group centroids by five-degree longitude and latitude cells. Cluster inference uses G−1 degrees of freedom. Fewer than three countries preclude country-cluster inference. Singleton-dependent HC3 contrasts and nonestimable uncertainty remain blank. Quantile models report a check-loss pseudo-R², with a linear-programming optimum check. Density-based errors are withheld at a fitted atom or undefined density.

Moran’s I uses eight nearest neighbours on a sphere, with row-standardized inverse distance. Coincident distances are floored at one metre, with catalog order resolving ties. The two-sided residual permutation test centres the reference statistic at −1/(N−1). It uses 999 permutations and the plus-one correction. The sample includes 26 repeated centroid locations beyond the first record and two repeated OpenStreetMap polygon sources outside China. Distinct catalog identifiers remain in the analysis.

### Sensitivity counts and deficit rankings

Family 1 is the post-pandemic baseline. Families 2–4 use 2019, 2020–2022 and the full seven years. Families 5–8 use local, non-English and English readership and language breadth. Family 9 excludes landscape articles or retains only documented exact articles. Family 10 scales attention by area. Family 11 varies the threatened taxon. Family 12 substitutes specimen density and family 13 requires exact GBIF spatial queries. Family 14 fits the lower quartile, median and upper quartile. Family 15 omits China, the United States, Canada or Italy in turn. Family 16 requires local 2022 income and an observed designation year. Absent countries and empty samples have explicit status fields.

Stability counts exclude the baseline and require an estimable nonzero slope. Individual variants agree with the baseline when signs match above the absolute tolerance of 10⁻⁸. Family agreement requires every estimable variant to match. The spatial criterion adds p below 0.05. These are correlated checks of a shared dataset. Multiple variants cannot be interpreted as independent replications.

The conservation attention deficit index subtracts standardized log readership from a standardized average of threatened and small-range richness scores. Each input richness score is standardized before averaging. Population standard deviations define the units. One site lacks the richness needed for the index. Table S7 retains both raw components and the final scores for the highest 35 and lowest 20 eligible records. Values refer to the pooled frame. Reserve identifiers break cutoff ties. A zero readership value can coexist with a missing raw article count in an unlinked reserve.

## Supplementary Notes

### Reading the tables

Tables S1–S7 preserve every row, field and populated value in the eight source CSV files. S1a describes distributions and S1b gives the matching between-group tests. Blank source cells mean unavailable or inapplicable. The Markdown tables follow the original row and column order. The PDF presents the same fields in narrower panels joined by source row number. For regression tables a fit number links shared design fields to coefficient rows. Blank columns are identified in the panel notes. Long repeated text may appear under a dictionary key with its verbatim expansion in the same table. Numerical entries retain their source precision throughout.

### Interpretation of selected contrasts

The all-China designation ratio compares arithmetic means over all 37 designated and 390 strict reserves. The corresponding positive-view comparison has only 29 and 125 observations. Neither comparison supplies a counterfactual for designation. The continental variance comparison uses linked China, all North America and all Europe with complete covariates. The biodiversity block includes museum specimens. Its contribution changes materially when all Chinese reserves enter the fit. For the trail–road comparison the direct spatial contrast has p = 0.094 even though the trail coefficient alone has p below 0.001. The exact-article subset and the lower quartile account for the two linked-China cableway estimates that miss the spatial threshold.
"""

SI_HINTS = {
    "S1a": "Means and quartiles use available site values. The coverage percentage refers to the sample in each row.",
    "S1b": "Ratios compare A with B. A positive Cliff delta places group A higher in the rank distribution.",
    "S2": "Raw, log and partial associations retain separate uncertainty estimates and their appropriate denominators.",
    "S3": "Use the term and effect fields to distinguish slopes, intercept contrasts, Wald differences and average probability changes.",
    "S4": "Shapley R² is the contribution in variance units. The percentage share divides by full-model R².",
    "S5": "Paired summaries and adjusted regressions occupy distinct rows. Positive paired differences refer to the gateway minus the core.",
    "S6": "The focal field identifies the term under test. Status records preserve inapplicable and empty comparisons.",
    "S7": "Source names are retained in their recorded languages. Rank is counted separately from the high and low ends of the index.",
}


def si_markdown():
    with SI.open("w", encoding="utf-8", newline="\n") as out:
        out.write(SI_INTRO.strip() + "\n")
        for code, title, stem in SOURCES:
            entries = data(code)
            out.write(f"\n## Table {code}. {title}\n\n{SI_HINTS[code]}\n\n")
            out.write(f"Source: \x60{stem}.csv\x60. Records: {len(entries)}.\n\n")
            out.write(mdtable([list(entries[0])] + [list(r.values()) for r in entries]) + "\n")


def notes_pages():
    sections = []
    for p in SI_INTRO.strip().split("\n\n"):
        if p.startswith("#"):
            n = len(p) - len(p.lstrip("#"))
            sections.append((["","title","h1","h2"][n], p[n:].strip()))
        else: sections.append(("p",p))
    buf = io.BytesIO()
    writer = fitz.DocumentWriter(buf)
    dev = writer.begin_page(A4)
    y = TOP
    for group in bundle(sections):
        story = fitz.Story("".join(tag(k,s) for k,s in group), user_css=CSS)
        more, rect = story.place(fitz.Rect(LEFT,y,RIGHT,END))
        if more:
            writer.end_page()
            dev = writer.begin_page(A4)
            more, rect = story.place(fitz.Rect(LEFT,TOP,RIGHT,END))
        assert not more
        story.draw(dev)
        y = rect[3]
    writer.end_page()
    writer.close()
    return fitz.open(stream=buf.getvalue(),filetype="pdf")


ROMAN = fitz.Font("tiro")
BOLD = fitz.Font("tibo")
CJK = fitz.Font("china-s")
TABLE_FONT = 8.4


@lru_cache(32000)
def width(s, bold=False):
    return (BOLD if bold else ROMAN).text_length(s,fontsize=TABLE_FONT)


@lru_cache(32000)
def lines_in(s, avail, bold=False):
    if not s: return ("",)
    if width(s, bold) <= avail: return (s,)
    lines = []
    while s:
        lo, hi = 1, len(s)
        while lo < hi:
            mid = (lo + hi + 1)//2
            if width(s[:mid], bold) <= avail: lo = mid
            else: hi = mid - 1
        chunk = s[:lo]
        if lo < len(s):
            candidates = [m.end() for m in re.finditer(r"[\s_/+|]", chunk)]
            if candidates and candidates[-1] >= lo * .45: lo = candidates[-1]
        lines.append(s[:lo].rstrip())
        s = s[lo:].lstrip()
    return tuple(lines)


def split_records(code, records):
    """Normalize repeated fit metadata; check lossless reconstruction before layout."""
    if code not in ("S3", "S6"):
        return [("Source records", [{"row":str(i), **r} for i,r in enumerate(records,1)])]
    fields = list(records[0])
    shared = fields[:fields.index("term")]
    if code == "S6":
        shared += ["test","variant","eligible_frame","frame_filter_removed","status"]
    fits, coefs, lookup = [], [], {}
    for i, row in enumerate(records,1):
        key = tuple(row[f] for f in shared)
        if key not in lookup:
            num = str(len(fits)+1)
            lookup[key] = num
            fits.append({"fit":num, **dict(zip(shared,key))})
        coef = {"row":str(i), "fit":lookup[key], **{f:v for f,v in row.items() if f not in shared}}
        coefs.append(coef)
        restored = {**fits[int(coef["fit"])-1], **coef}
        assert all(restored[f] == row[f] for f in fields)
    return [("Model estimates", coefs), ("Fit definitions", fits)]


def make_bands(records, identify):
    fields = [f for f in records[0] if f != identify]
    empty = [f for f in fields if all(not r[f] for r in records)]
    fields = [f for f in fields if f not in empty]
    for name in ("term","estimate","metric","sample","fit","rank","name_en"):
        if name in fields: fields.remove(name); fields.insert(0,name)
    size = {f:min(150,max(39,width(f.replace("_"," "), True)+8,
               max(width(r[f]) for r in records)+8)) for f in fields}
    idw = 30
    bands, band, total = [], [], idw
    for f in fields:
        if band and total + size[f] > WIDTH:
            bands.append(band)
            total, band = idw, []
        band.append(f)
        total += size[f]
    if band: bands.append(band)
    return bands, size, empty


class SupplementPages:
    def __init__(self, doc):
        self.doc = doc
        self.page = self.writer = None

    def finish(self):
        if self.writer is not None:
            self.writer.write_text(self.page)
            self.writer = None

    def start(self, title, label):
        self.finish()
        self.page = self.doc.new_page(width=A4.width,height=A4.height)
        self.writer = fitz.TextWriter(A4)
        self.writer.append((LEFT,TOP+13),title,font=BOLD,fontsize=14)
        self.writer.append((LEFT,TOP+30),label,font=ROMAN,fontsize=10)
        self.y = TOP+41

    def draw_row(self, values, sizes, bold=False):
        cells = [lines_in(v, round(w-6,1), bold) for v,w in zip(values,sizes)]
        h = max(map(len,cells))*10.5 + 5
        if self.y+h > END: return False
        x = LEFT
        for textlines, w in zip(cells,sizes):
            for i, line in enumerate(textlines):
                font = CJK if re.search(r"[\u3000-\u9fff]",line) else (BOLD if bold else ROMAN)
                if line: self.writer.append((x+2,self.y+9+10.5*i),line,font=font,fontsize=TABLE_FONT)
            x += w
        self.y += h
        self.page.draw_line((LEFT,self.y-1),(RIGHT,self.y-1), color=(.52,)*3 if bold else (.86,)*3,width=.3)
        return True

    def table(self, code, title, part, records, legend):
        identify = next(iter(records[0]))
        bands, widths, empty = make_bands(records, identify)
        for n, fields in enumerate(bands,1):
            sizes = [30] + [widths[f] for f in fields]
            spare = WIDTH-sum(sizes)
            for j in range(1,len(sizes)): sizes[j] += spare/len(fields)
            names = [identify] + fields
            def header():
                self.start(f"Table {code}. {title}", f"{part}   ·   Panel {n} of {len(bands)}")
                assert self.draw_row([f.replace("_"," ") for f in names], sizes, True)
            header()
            for row in records:
                values = [row[f] for f in names]
                if not self.draw_row(values,sizes):
                    header()
                    assert self.draw_row(values,sizes), (code,values)
        if empty:
            legend.append({"key":part+" / blank fields","value":", ".join(empty)})


def si_pdf():
    with notes_pages() as doc:
        layout = SupplementPages(doc)
        contents = []
        for code, title, _ in SOURCES:
            page_no = len(doc)+1
            contents.append([1,f"Table {code}. {title}",page_no])
            legend = []
            string_keys = {}
            for part, records in split_records(code, data(code)):
                compressed = []
                for row in records:
                    out = dict(row)
                    for f,v in row.items():
                        if len(v) > 40:
                            if v not in string_keys:
                                key = f"T{len(string_keys)+1:03d}"
                                string_keys[v] = key
                                legend.append({"key":key,"value":v})
                            out[f] = string_keys[v]
                            assert legend and v == next(e["value"] for e in legend if e["key"] == out[f])
                    compressed.append(out)
                layout.table(code,title,part,compressed,legend)
            if legend:
                sizes = [103,WIDTH-103]
                def legend_page():
                    layout.start(f"Table {code}. {title}","Text keys and fields blank throughout a panel")
                    assert layout.draw_row(["Key or panel","Verbatim text or field names"],sizes,True)
                legend_page()
                for row in legend:
                    if not layout.draw_row(list(row.values()),sizes):
                        legend_page()
                        assert layout.draw_row(list(row.values()),sizes)
        layout.finish()
        for i,page in enumerate(doc,1): frame(page,i,"Supplement")
        doc.set_toc([[1,"Supplementary methods and notes",1], *contents])
        doc.set_metadata({"title":TITLE+" — Supplementary Information","author":AUTHOR})
        doc.subset_fonts()
        doc.save(SUP, garbage=4, deflate=True, no_new_id=True)

MANIFEST = AUD / "MANIFEST_SHA256.json"
GUIDE = AUD / "README_REPLICATION.md"


def narrative_sources():
    items = blocks(MD.read_text("utf-8"))
    md = []
    active = False
    for k,s in items:
        if k == "h1" and s == "Abstract": active = True
        if k == "h1" and s == "Funding": active = False
        if active and k == "p": md.append(s)
    text = TEX.read_text("utf-8").split(r"\section*{Abstract}",1)[1].split(r"\section*{Funding}",1)[0]
    text = re.sub(r"\\begin\{(figure|table)\}.*?\\end\{\1\}", "", text, flags=re.S)
    paragraphs = [s.strip() for s in text.split("\n\n") if s.strip() and not s.strip().startswith("\\")]
    def from_tex(s):
        s = re.sub(r"\\cite\{([^}]+)\}", lambda m: "["+", ".join(str(KEYS.index(k)+1) for k in m[1].split(","))+"]", s)
        return re.sub(r"\\([&%#_$])",r"\1",s)
    tex = [from_tex(s) for s in paragraphs]
    assert md == tex, "Narrative mismatch between Markdown and LaTeX"
    return {"Markdown":md,"LaTeX":tex}


def cadence(paragraphs):
    split = lambda p: re.split(r"(?<=[.!?])\s+",re.sub(r"\s*\[[\d, ]+\]","",p.strip()))
    words = lambda s: re.findall(r"[\w]+(?:[’'.–-][\w]+)*",s)
    sentences = [s for p in paragraphs for s in split(p) if s]
    lengths = [len(words(s)) for s in sentences]
    intro_first = len(words(split(paragraphs[1])[0]))
    abstract_first = lengths[0]
    assert 12 <= intro_first <= 18 and 12 <= abstract_first <= 18
    abstract_words = sum(len(words(s)) for s in split(paragraphs[0]))
    result = {"words":sum(lengths),"sentences":len(lengths),"abstract_words":abstract_words,
              "mean_words":sum(lengths)/len(lengths),
              "pct_sentences_le_16_words":100*sum(n<=16 for n in lengths)/len(lengths)}
    assert 200 <= abstract_words <= 220 and 4200 <= result["words"] <= 4800
    assert 13 <= result["mean_words"] <= 15.8 and result["pct_sentences_le_16_words"] >= 65
    return result


def verify_si():
    body = SI.read_text("utf-8")
    total = 0
    for code,title,stem in SOURCES:
        section = body.split(f"\n## Table {code}. {title}\n",1)[1].split("\n## Table ",1)[0]
        printed = [line for line in section.splitlines() if line.startswith("|")]
        def decode(line):
            return [v.strip().replace(r"\|","|") for v in re.split(r"(?<!\\)\|",line[1:-1])]
        records = data(code)
        assert decode(printed[0]) == list(records[0])
        assert len(printed)-2 == len(records)
        for line,row in zip(printed[2:],records):
            assert decode(line) == list(row.values()), (code,row)
        total += len(records)
    return total


def verify_pdfs(render=False):
    figures = {}
    with fitz.open(PDF) as doc:
        assert all(doc.xref_get_key(i,"Subtype")[1] != "/Image" for i in range(1,doc.xref_length()))
        for i in range(1,5):
            with fitz.open(FIG / f"Fig{i}.pdf") as source:
                found = []
                for j,page in enumerate(doc,1):
                    assert abs(page.rect.width - A4.width)<.001 and abs(page.rect.height-A4.height)<.001
                    for _,_,parent,box in page.get_xobjects():
                        rect = fitz.Rect(box) * page.transformation_matrix
                        if parent or abs(rect.height-source[0].rect.height)>.015: continue
                        assert abs(rect.width-WIDTH)<.002 and abs(rect.x0-LEFT)<.002
                        assert rect.y0>=TOP-.01 and rect.y1<=END+.01
                        assert page.search_for(f"Figure {i}.")
                        # Text from the original form must also be present at the transformed position.
                        label = source[0].get_text("words")[-1][4]
                        assert label in page.get_text(clip=rect+(-1,-1,1,1))
                        found.append(j)
                assert len(found)==1, (i,found)
                figures[i] = found[0]
        assert len(set(figures.values()))==4
        expected = {f"page_{j:02d}.png" for j in figures.values()}
        if render: PROOF.mkdir(exist_ok=True)
        for j in figures.values():
            f = PROOF / f"page_{j:02d}.png"
            pix = doc[j-1].get_pixmap(dpi=150,alpha=False)
            if render: pix.save(f)
            proof = fitz.Pixmap(str(f))
            assert (proof.width,proof.height)==(pix.width,pix.height) and proof.samples==pix.samples
        assert expected == {p.name for p in PROOF.glob("page_*.png")}, "Unexpected page proof(s)"
        preprint_count=len(doc)
    with fitz.open(SUP) as doc:
        assert all(abs(p.rect.width-A4.width)<.001 and abs(p.rect.height-A4.height)<.001 for p in doc)
        assert len(doc.get_toc())==1+len(SOURCES)
        for code,title,_ in SOURCES:
            entry=next(t for _,t,_ in doc.get_toc() if t==f"Table {code}. {title}")
            assert entry
        si_count=len(doc)
    return {"preprint_pages":preprint_count,"figure_pages":figures,"supplement_pages":si_count,"raster_objects":0}


def verify_word():
    doc = Document(WORD)
    assert len(doc.tables)==2 and len(doc.inline_shapes)==4
    assert all(shape.width==Mm(159.2) for shape in doc.inline_shapes)
    assert all(abs(getattr(doc.sections[0],k).mm - v)<.02 for k,v in (("page_width",210),("page_height",297)))
    for t, rows in zip(doc.tables,main_tables()):
        assert [[c.text for c in r.cells] for r in t.rows]==rows
    with zipfile.ZipFile(WORD) as z:
        for i in range(1,5):
            assert z.read(f"word/media/image{i}.png")==(FIG/f"Fig{i}.png").read_bytes()
    full = "\n".join(p.text for p in doc.paragraphs)
    for ref in references(): assert ref["doi"] in full


def release_files():
    return sorted(set([*TABLES.glob("*.csv"),*TABLES.glob("*.parquet"),*TABLES.glob("*.json"),
                       *FIG.rglob("*.pdf"),*FIG.rglob("*.png"),OUT/"verified_references_crossref.json",
                       MD,TEX,BIB,WORD,PDF,SI,SUP,GUIDE,Path(__file__).resolve(),*PROOF.glob("page_*.png")]))


def manifest_values():
    return {p.relative_to(ROOT).as_posix():digest(p) for p in release_files()}


def io_limits(event,args):
    if event in {"socket.connect","socket.getaddrinfo","os.rename","os.replace"}:
        raise PermissionError(f"Unsupported publication operation: {event}")
    if event=="open" and isinstance(args[0],(str,bytes)):
        path, _, flags=args
        if flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND):
            target=Path(os.fsdecode(path)).resolve()
            allowed={MD,TEX,BIB,WORD,PDF,SI,SUP,MANIFEST}
            if target not in allowed and not (target.parent==PROOF and re.fullmatch(r"page_\d+\.png",target.name)):
                raise PermissionError(f"Unexpected output: {target}")


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only",action="store_true",help="Validate the existing release without changing files")
    parser.add_argument("--prose-audit",type=Path,help="Optional independent prose-audit script")
    args=parser.parse_args()
    sys.addaudithook(io_limits)
    frozen=json.loads((TABLES/"summary_key_findings_metrics.json").read_text("utf-8"))
    for _,_,stem in SOURCES:
        name=stem+".csv"
        assert digest(TABLES/name)==frozen["audit"]["output_sha256"][name]
    if not args.verify_only:
        items=blocks(update_sources())
        latex(items)
        preprint(items)
        word_document(items)
        si_markdown()
        si_pdf()
    stats={name:cadence(p) for name,p in narrative_sources().items()}
    assert len(set(re.findall(r"\\includegraphics\[width=159.2mm\]\{\.\./05_figures/Fig(\d)\.pdf\}",TEX.read_text("utf-8"))))==4
    count=verify_si()
    pdf_stats=verify_pdfs(render=not args.verify_only)
    verify_word()
    if args.prose_audit:
        subprocess.run([sys.executable,"-B","-X","utf8",str(args.prose_audit),str(MD),str(TEX)],check=True)
    hashes=manifest_values()
    if args.verify_only:
        assert hashes==json.loads(MANIFEST.read_text("utf-8"))["sha256"]
    else:
        write(MANIFEST,json.dumps({"algorithm":"SHA-256","sha256":hashes},indent=2,ensure_ascii=False)+"\n")
    outputs=[MD,TEX,BIB,WORD,PDF,SI,SUP,GUIDE,Path(__file__).resolve(),MANIFEST,*PROOF.glob("page_*.png")]
    if os.name=="nt":
        for p in outputs:
            subprocess.run(["icacls",str(p),"/verify"],check=True,stdout=subprocess.PIPE)
    print(json.dumps({"cadence":stats,"references":len(KEYS),"source_rows_in_supplement":count,
                      **pdf_stats,"release_hashes":len(hashes),"verified_output_files":len(outputs)},indent=2))


if __name__ == "__main__":
    main()
