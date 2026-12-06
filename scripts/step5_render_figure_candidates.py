"""Render and verify the twelve print-size protected-area figure candidates."""
import os

os.environ["GDAL_PAM_ENABLED"] = "NO"
os.environ["PROJ_NETWORK"] = "OFF"
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import argparse
import hashlib
import itertools
import json
import math
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ENV_LIB = Path(sys.prefix) / "Library"
if os.name == "nt":
    DLL_DIRECTORY = os.add_dll_directory(str(ENV_LIB / "bin"))
    os.environ["GDAL_DATA"] = str(ENV_LIB / "share/gdal")
    os.environ["PROJ_DATA"] = str(ENV_LIB / "share/proj")

ROOT = Path(__file__).resolve().parents[1]
TABLES = ROOT / "04_results_tables"
OUT = ROOT / "05_figures" / "figure_candidates"
# Keep even the plotting library's transient font index in the figure directory.
FONT_CACHE = tempfile.TemporaryDirectory(prefix=".fonts_", dir=OUT)
os.environ["MPLCONFIGDIR"] = FONT_CACHE.name
import matplotlib
matplotlib.use("Agg")

from PIL import Image
import pymupdf as fitz
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.backends.backend_agg import FigureCanvasAgg, RendererAgg
from matplotlib.collections import LineCollection, PolyCollection, PathCollection
from matplotlib.colors import LinearSegmentedColormap, Normalize, to_rgb
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
from matplotlib.text import Text
from matplotlib.transforms import Bbox
from pyproj import Transformer
from scipy import stats
from shapely import make_valid, build_area
from shapely.geometry import box, MultiLineString
from shapely.ops import transform
from shapely.plotting import patch_from_polygon

WIDTH = 159.2
HEIGHT = {1: 114, 2: 98, 3: 106, 4: 100}
CACHE = Path(os.environ.get("EXTERNAL_DATA_CACHE", "./external_cache"))
LAND = CACHE / "polygons/natural_earth/ne_50m_admin_0_countries.shp"
INK, MUTE, HAIR = "#1F2937", "#526171", "#CBD5E1"
REG = ["US_National_Park", "Canada_National_Park", "US_Refuge_Monument_Wilderness",
       "Europe_National_Park", "China_5A_WHS_Reserve", "China_Strict_NNR"]
SHORT = dict(zip(REG, ["US NP", "Canada NP", "US refuge", "Europe NP", "China 5A/WHS", "China strict NNR"]))
POOLED, VISIBLE, CHINA, EUROPE, NORTH = ("ALL_726", "WIKI_456", "China_Wiki_157",
                                        "Europe_National_Park_137", "North_America_162")
TH, END, INAT = "z_iucn_threatened", "z_iucn_endemic", "log_core_gbif_inat_per_km2"
CABLE = "has_cableway_core_or_gw5km"
DIVERGE = LinearSegmentedColormap.from_list("attention_deficit", ["#1B6B63", "#F7F4EA", "#B93A2B"], 257)
NORM = Normalize(-2.5, 2.5, clip=True)


def load_inputs():
    names = {
        "pa": "master_cross_continental_pa_panel_726", "reg": "table1_regime_summary_and_tests",
        "pair": "table1b_key_pairwise_tests", "corr": "table2_dual_truth_correlations",
        "model": "table3_multivariate_ols_hurdle_and_interactions",
        "shap": "table3b_variance_decomposition", "edge": "table4_core_vs_gateway_spillovers",
        "sens": "table5_robustness_sensitivity_battery", "atlas": "table6_priority_attention_deficit_atlas"
    }
    summary = json.loads((TABLES / "summary_key_findings_metrics.json").read_text(encoding="utf-8"))
    audit = summary["audit"]
    tables = {}
    for key, stem in names.items():
        path = TABLES / (stem + ".csv")
        assert hashlib.sha256(path.read_bytes()).hexdigest() == audit["output_sha256"][path.name], path
        tables[key] = pd.read_csv(path, low_memory=False, float_precision="round_trip")
    assert tables["pa"].pa_id.is_unique and len(tables["pa"]) == audit["rows"]
    assert tables["pa"].cadi_global.count() == audit["n_cadi"]
    tables["audit"] = audit
    return tables


def one(df, **criteria):
    mask = pd.Series(True, index=df.index)
    for col, value in criteria.items():
        mask &= df[col].eq(value)
    match = df.loc[mask]
    if len(match) != 1:
        raise ValueError(f"{criteria} matched {len(match)} rows")
    return match.iloc[0]


def signed(x, digits=2):
    return f"{x:+.{digits}f}".replace("-", "−")


@dataclass(frozen=True)
class Style:
    variant: str
    colors: tuple
    heading: str
    markers: tuple


STYLES = {
    "A": Style("A", ("#1D4E89", "#A63446", "#475569", "#B6C6D4"), "DejaVu Serif", ("o", "D", "s")),
    "B": Style("B", ("#1B6B63", "#C45A3B", "#3B6E9C", "#C68B2C"), "Arial", ("o", "D", "^")),
    "C": Style("C", ("#325A45", "#98643F", "#4D7089", "#C4C8BD"), "Georgia", ("o", "s", "D")),
}


class RGBCanvas(FigureCanvasAgg):
    """Write RGB pixels directly to the path supplied by Figure.savefig."""
    def get_renderer(self):
        # Round the pixel lattice to the nearest integer without changing PDF geometry.
        width,height=self.figure.bbox.size
        key=(round(width),round(height),self.figure.dpi)
        if getattr(self,"_lastKey",None)!=key:
            self.renderer=RendererAgg(*key)
            self._lastKey=key
        return self.renderer

    def print_png(self, filename_or_obj, *, metadata=None, pil_kwargs=None, **kwargs):
        self.draw()
        pixels = Image.fromarray(np.asarray(self.buffer_rgba())).convert("RGB")
        pixels.save(filename_or_obj, format="PNG", dpi=(self.figure.dpi,) * 2, compress_level=7)


class Page:
    """Place panels in physical millimetres, measured from the upper left."""
    def __init__(self, number, style):
        self.number, self.s, self.h = number, style, HEIGHT[number]
        self.fig = plt.figure(figsize=(WIDTH / 25.4, self.h / 25.4), dpi=150, facecolor="white")
        RGBCanvas(self.fig)
        self.c = style.colors
        self.details = {}

    def txt(self, x, y, label, *, size=8, ha="left", color=INK, bold=False, family="Arial", **kw):
        if "₁" in label:
            family="DejaVu Sans"
        return self.fig.text(x / WIDTH, 1-y/self.h, label, fontsize=size, ha=ha, va="center",
                             family=family, color=color, weight="bold" if bold else "normal", **kw)

    def rect(self, x, y, w, h, color, z=-1):
        self.fig.add_artist(Rectangle((x/WIDTH, 1-(y+h)/self.h), w/WIDTH, h/self.h,
                                    transform=self.fig.transFigure, facecolor=color, lw=0, zorder=z))

    def header(self, tag, title, x, y, w):
        if self.s.variant == "C":
            self.rect(x-0.8, y-3.3, w, 6.6, "#F3F4F6")
        brackets = self.s.variant == "A"
        self.txt(x, y, f"({tag})" if brackets else tag, size=11.7, bold=True)
        self.txt(x+(7.1 if brackets else 4.8), y, title, size=9.6, bold=True, family=self.s.heading)

    def ax(self, x, y, w, h, xlim=None, ylim=None):
        a = self.fig.add_axes([x/WIDTH, 1-(y+h)/self.h, w/WIDTH, h/self.h], facecolor="none")
        a._layout_mm = (x, y, w, h)
        a.spines[:].set_visible(False)
        a.set_xticks([])
        a.set_yticks([])
        if xlim is not None:
            a.set_xlim(xlim)
        if ylim is not None:
            a.set_ylim(ylim)
        return a

    def xaxis(self, a, ticks, label=None):
        a.spines["bottom"].set_visible(True)
        a.set_xticks(ticks)
        a.tick_params(axis="x", direction="out", length=3 if self.s.variant=="C" else 2,
                      pad=1.7, labelsize=8)
        if label:
            a.set_xlabel(label, fontsize=9.5, labelpad=2)

    def zero(self, a, vertical=True):
        fn = a.axvline if vertical else a.axhline
        fn(0, color="#778390", ls=(0,(3,2.6)), lw=.75, zorder=0).set_gid("reference")

    def interval(self, a, x, y, lo, hi, i=0, hollow=False, vertical=False):
        line = a.plot([y,y] if vertical else [lo,hi], [lo,hi] if vertical else [y,y],
                      color=self.c[i], lw={"A":.85,"B":3.4,"C":1.4}[self.s.variant],
                      alpha=.18 if self.s.variant=="B" else 1, solid_capstyle="butt")[0]
        if self.s.variant == "B":
            a.plot(*line.get_data(), color=self.c[i], lw=.7)
        if self.s.variant == "A":
            a.plot(*line.get_data(), ls="none", marker="_" if vertical else "|",
                   ms=2.7, mew=.65, color=self.c[i])
        a.plot(y if vertical else x, x if vertical else y, ls="none", marker=self.s.markers[i%3],
               ms=3.4 if self.s.variant!="C" else 3.6, mew=.75,
               mec=self.c[i], mfc="white" if hollow else self.c[i], zorder=4)

    def key(self, x, y, label, i, hollow=False):
        self.fig.add_artist(Line2D([x/WIDTH], [1-y/self.h], transform=self.fig.transFigure,
                            ls="none", marker=self.s.markers[i%3], ms=3.6, mew=.8,
                            mec=self.c[i], mfc="white" if hollow else self.c[i]))
        self.txt(x+2.1, y, label, color=self.c[i], size=7.7)


def rows_axis(p, x, w, first, last, n, limits, ticks):
    gap = (last-first)/(n-1)
    a = p.ax(x, first-.48*gap, w, last-first+.96*gap, limits, (n-.52, -.48))
    p.xaxis(a, ticks)
    return a


def walked(g, types):
    if g.is_empty:
        return
    if g.geom_type in types:
        yield g
    elif hasattr(g, "geoms"):
        for item in g.geoms:
            yield from walked(item, types)


@lru_cache(maxsize=1)
def countries():
    """Read the ESRI Polygon records without opening a driver or creating sidecars."""
    features=[]
    with LAND.open("rb") as stream:
        header=stream.read(100)
        assert struct.unpack_from(">i",header)[0]==9994
        assert struct.unpack_from("<ii",header,28)==(1000,5)
        while record_header:=stream.read(8):
            _,words=struct.unpack(">ii",record_header)
            record=stream.read(words*2)
            assert len(record)==words*2 and struct.unpack_from("<i",record)[0]==5
            parts,points=struct.unpack_from("<ii",record,36)
            offsets=np.frombuffer(record,"<i4",parts,offset=44)
            xy=np.frombuffer(record,"<f8",points*2,offset=44+4*parts).reshape(-1,2)
            rings=np.split(xy,offsets[1:])
            assert all(np.array_equal(r[0],r[-1]) for r in rings)
            features.append(make_valid(build_area(MultiLineString(rings))))
    return features


@lru_cache(maxsize=4)
def basemap(crs, limits, bounds, tolerance):
    tf = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    region = box(*bounds)
    frame = box(limits[0], limits[2], limits[1], limits[3])
    polygons, strokes = [], []
    for country in countries():
        if not country.intersects(region):
            continue
        for component in walked(country.intersection(region), {"Polygon"}):
            g = make_valid(transform(tf.transform, component)).simplify(tolerance, preserve_topology=True)
            if not g.intersects(frame):
                continue
            polygons.extend(walked(g.intersection(frame), {"Polygon"}))
            for area in walked(g, {"Polygon"}):
                for seg in walked(area.boundary.intersection(frame), {"LineString"}):
                    strokes.append(np.asarray(seg.coords))
    return polygons, strokes


def spread_symbols(xy, spacing):
    """Separate coincident ink in print space, preserving the catalog locations as leaders."""
    occupied = {}
    positions = []
    for point in xy:
        for j in itertools.count():
            r = spacing * .43 * np.sqrt(j)
            phi = j * 2.399963229728653
            q = point + r*np.array([np.cos(phi), np.sin(phi)])
            cell = np.floor(q/spacing).astype(int)
            nearby = (other for dx,dy in itertools.product((-1,0,1), repeat=2)
                      for other in occupied.get((cell[0]+dx,cell[1]+dy), []))
            if all(np.linalg.norm(q-other) >= spacing for other in nearby):
                positions.append(q)
                occupied.setdefault(tuple(cell), []).append(q)
                break
    return np.array(positions)


def regional_map(p, frame, rows, center, bounds, anchor=None, world=False):
    left,top,w,h=frame
    crs = ("+proj=eqearth +lon_0=-50 +datum=WGS84 +units=m" if world else
           f"+proj=laea +lat_0={center[1]} +lon_0={center[0]} +datum=WGS84 +units=m")
    tf=Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    xy=np.column_stack(tf.transform(rows.lon.to_numpy(), rows.lat.to_numpy()))
    low,high=xy.min(axis=0),xy.max(axis=0)
    unit=max((high[0]-low[0])/(w-3.4), (high[1]-low[1])/(h-3.4))
    mid=(high+low)/2
    lim=(mid[0]-w*unit/2, mid[0]+w*unit/2, mid[1]-h*unit/2, mid[1]+h*unit/2)
    a=p.ax(*frame, lim[:2], lim[2:])
    a.set_axis_off()
    polys,segments=basemap(crs,lim,bounds,unit*.046)
    for g in polys:
        patch=patch_from_polygon(g,facecolor="#F4F5F7",edgecolor="none",linewidth=0)
        patch.set_gid("basemap")
        a.add_patch(patch)
    line=LineCollection(segments, colors="#CBD5E1", linewidths=.35, zorder=1)
    line.set_gid("basemap")
    a.add_collection(line)
    drawn=spread_symbols(xy/unit, .64 if not world else .72)*unit
    moved=np.linalg.norm(drawn-xy,axis=1)/unit
    if (moved>.23).any():
        links=LineCollection(np.stack([xy[moved>.23],drawn[moved>.23]],axis=1),
                             colors="#81909C",linewidths=.27,zorder=2)
        a.add_collection(links)
    special=rows.subregion_regime.eq(REG[4]).to_numpy()
    for mask,marker in [(~special,"o"),(special,"D")]:
        if mask.any():
            a.scatter(*drawn[mask].T,s=3.4 if marker=="o" else 4.5,c=rows.cadi_global.to_numpy()[mask],
                      cmap=DIVERGE,norm=NORM,marker=marker,edgecolors="#586472" if marker=="o" else INK,
                      linewidths=.20 if marker=="o" else .50,zorder=3)
    if anchor:
        pa_id,label,xtext=anchor
        i=rows.index.get_loc(rows.loc[rows.pa_id.eq(pa_id)].index.item())
        xx,yy=drawn[i]
        xf=left+(xx-lim[0])/unit
        yf=top+h-(yy-lim[2])/unit
        # The label sits in the dedicated margin below its map.
        p.fig.add_artist(Line2D([xf/WIDTH,xtext/WIDTH],[1-yf/p.h,1-(top+h+.45)/p.h],
                         transform=p.fig.transFigure,lw=.45,color=MUTE,zorder=2))
        p.txt(xtext,top+h+2.45,label,size=7.5,ha="center")
    return rows.pa_id.tolist(), moved.max()


def figure1(p,d):
    pa=d["pa"].dropna(subset=["cadi_global"]).sort_values("pa_id")
    p.header("a","Geography of attention deficits",2.7,4.0,154)
    p.txt(156,4.1,f"{len(pa):,} areas · leaders link displaced sites",ha="right",color=MUTE)
    na=pa.region.eq("North_America")
    eu=pa.region.eq("Europe")
    offshore=(na & ((pa.lon.lt(-140) & pa.lat.lt(40)) | pa.lat.lt(20))) | (eu & pa.lat.lt(35))
    panels=[
        ("North America",(2.8,13,50.2,31.2),pa[na & ~offshore],(-103,53),(-180,-2,2,89.9),
         ("NA_063","Yellowstone",13)),
        ("Europe",(55.7,13,43.0,31.2),pa[eu & ~offshore],(13,54),(-72,5,103,89),
         ("EU_238","Killarney",62.3)),
        ("China",(101.2,13,55.2,31.2),pa[pa.region.eq("China")],(106,35),(35,-4,170,85),
         ("CN_NNR_008","Gaoligong Mountains",119.7))]
    ids,shifts=[],[]
    for title,frame,rows,center,bounds,anchor in panels:
        assert anchor[0] in set(d["atlas"].pa_id)
        p.txt(frame[0]+frame[2]/2,10,title,ha="center",bold=True,size=8.5)
        i,s=regional_map(p,frame,rows,center,bounds,anchor)
        ids.extend(i)
        shifts.append(s)
    islands=pa[offshore]
    i,s=regional_map(p,(2.9,50.8,29,10.5),islands,None,(-179.9,-62,91,81),world=True)
    ids.extend(i)
    shifts.append(s)
    assert len(ids)==len(set(ids))==len(pa) and set(ids)==set(pa.pa_id)
    p.details.update(map_ids=len(ids),outlying=len(islands),max_shift_mm=float(max(shifts)))
    p.txt(33.0,54.0,"Outlying sites",size=7.5,bold=True)
    p.txt(33.0,58.0,f"{len(islands)} protected areas",size=7.5,color=MUTE)
    p.txt(67,52.1,"Global CADI",size=8.2,bold=True)
    x,y,w=67,54.4,35
    for j in range(100):
        p.rect(x+j*w/100,y,min(w-j*w/100,w/100+.32),1.9,DIVERGE(j/99),z=0)
    for xx,value,align in [(x,"≤−2.5","left"),(x+w/2,"0","center"),(x+w,"≥+2.5","right")]:
        p.txt(xx,59.1,value,size=7.5,ha=align,color=MUTE)
    p.txt(107.4,53,"Higher CADI = greater deficit",size=7.7)
    p.fig.add_artist(Line2D([109/WIDTH],[1-58.1/p.h],transform=p.fig.transFigure,ls="none",
                            marker="D",mec=INK,mfc="white",ms=3.5,mew=.7))
    p.txt(112,58.1,"China 5A/WHS reserve",size=7.7)

    p.header("b","Regime medians",2.7,65.4,77.2)
    p.header("c","Regional associations",82.3,65.4,74.6)
    first,last=79.3,99.6
    for i,key in enumerate(REG):
        p.txt(2.7,first+(last-first)*i/5,SHORT[key],size=8.0)
    for j,(metric,x,w,lim,ticks,label) in enumerate([
            ("iucn_threatened_mean",25,24,(-1.6,18.4),[0,8,16],"IUCN threatened"),
            ("views_2325_zero",53.7,24,(-.5,6.5),[0,3,6],"Log₁₀ views")]):
        p.txt(x+w/2,73.0,label,size=9.5,ha="center")
        a=rows_axis(p,x,w,first,last,6,lim,ticks)
        for i,key in enumerate(REG):
            r=one(d["reg"],sample=key,metric=metric)
            q=r[["q25","median","q75"]].astype(float).to_numpy()
            if j:
                # Quantiles are taken on the plotted scale (linear sample quantiles).
                raw=d["pa"].loc[d["pa"].subregion_regime.eq(key),metric]
                q=np.quantile(np.log10(1+raw),[.25,.5,.75])
            if p.s.variant=="C":
                a.add_patch(Rectangle((q[0],i-.14),q[2]-q[0],.28,
                                      facecolor=p.c[j],edgecolor="none",alpha=.22))
            p.interval(a,q[1],i,q[0],q[2],i=j,hollow=(j==0 and p.s.variant=="A"))
    p.txt(2.7,109.5,"Whiskers span the interquartile range.",color=MUTE,size=7.6)
    a=p.ax(91.7,74.3,40.7,25.8,(-1.5,37),(0,7))
    a.spines["left"].set_visible(True)
    a.set_yticks([0,3,6])
    a.tick_params(axis="y",length=2,pad=1.4,labelsize=8)
    a.set_ylabel("Log₁₀ views",fontsize=9.5,labelpad=1.2,family="DejaVu Sans")
    p.xaxis(a,[0,10,20,30],"Threatened vertebrates")
    groups=[(EUROPE,"Europe","Europe"),(NORTH,"North_America","N. America"),
            (CHINA,"China","China visible")]
    for j,(sample,region,label) in enumerate(groups):
        # Use all complete pairs, independent of whether a CADI value exists.
        sub=d["pa"]
        mask=sub.region.eq(region)
        if sample==CHINA:
            mask=mask & sub.has_wiki
        pairs=sub.loc[mask,["iucn_threatened_mean","views_2325_zero"]].dropna()
        x=pairs.iloc[:,0].to_numpy()
        y=np.log10(1+pairs.iloc[:,1].to_numpy())
        r=one(d["corr"],sample=sample,metric="iucn_threatened_mean")
        assert len(x)==r.N and np.isclose(stats.spearmanr(x,y).statistic,r.spearman_rho)
        fit=stats.linregress(x,y)
        xx=np.linspace(x.min(),x.max(),100)
        yy=fit.intercept+fit.slope*xx
        residual=y-fit.intercept-fit.slope*x
        se=np.sqrt(np.sum(residual**2)/(len(x)-2) *
                   (1/len(x)+(xx-x.mean())**2/np.sum((x-x.mean())**2)))
        ci=stats.t.ppf(.975,len(x)-2)*se
        a.fill_between(xx,yy-ci,yy+ci,color=p.c[j],alpha=.18,lw=0)
        a.plot(xx,yy,color=p.c[j],lw=1.15,ls=["-","--","-."][j])
        means=pairs.assign(logviews=y).groupby(pd.qcut(x,7,duplicates="drop"),observed=True)[
            ["iucn_threatened_mean","logviews"]].mean()
        a.plot(means.iloc[:,0],means.iloc[:,1],ls="none",marker=p.s.markers[j],ms=3,
               mfc="white" if j==1 else p.c[j],mec=p.c[j],mew=.65)
        p.txt(134.5,76.1+8*j,label,color=p.c[j],bold=True,size=7.5)
        p.txt(134.5,79.5+8*j,"ρ "+signed(r.spearman_rho,4),color=p.c[j],size=7.5)
    p.txt(156.5,111.2,"Attention = log₁₀(1 + multilingual views), 2023–25.",ha="right",size=7.5,color=MUTE)


def m2_scaling(d,sample):
    r=one(d["model"],model="M2_dual_truth",sample=sample,term=INAT)
    frame=d["pa"] if sample==POOLED else d["pa"].loc[d["pa"].has_wiki]
    terms=r.predictors.split(" + ")
    frame=frame.dropna(subset=terms+[r.outcome])
    assert len(frame)==r.N
    assert hashlib.sha256("\n".join(frame.pa_id).encode()).hexdigest()==r.sample_ids_sha256
    return frame[[INAT,TH,END]].std()/frame[r.outcome].std(), r


def figure2(p,d):
    p.header("a","Attention correlations",2.7,4.2,87.3)
    p.header("b","Controlled slopes",92.2,4.2,65)
    for x,j,sample,label in [(4.1,0,POOLED,"Global"),(41.5,1,VISIBLE,"Wiki-visible")]:
        n=d["audit"]["groups"][sample]
        p.key(x,12.0,f"{label} ({n})",j,hollow=j==1)
    p.txt(92.4,12,"Model M2 · country fixed effects",size=8,color=MUTE)
    p.txt(87.8,19,"1,000-draw bootstrap 95% CI",ha="right",size=7.5,color=MUTE)
    metrics=[
        ("Observer-dependent",19,[("GBIF human obs. / km²","core_gbif_human_obs_per_km2",25),
         ("iNaturalist / km²","core_gbif_inat_per_km2",31),("eBird / km²","core_gbif_ebird_per_km2",37)]),
        ("Visitor-independent",44,[("IUCN threatened vert.","iucn_threatened_mean",50),
         ("IUCN total vert.","iucn_vertebrates_mean",56),("IUCN endemic vert.","iucn_endemic_mean",62),
         ("Museum specimens / km²","core_gbif_specimen_per_km2",68)]),
        ("Commercial infrastructure",75,[("OSM tourism amenities","osm_core_tourism_total",81),
         ("Core cableways","has_cableway_core",87)])]
    a=p.ax(37.5,22.5,50.3,67.4,(-.8,.85),(89.9,22.5))
    p.xaxis(a,[-.6,0,.6])
    p.zero(a)
    for title,top,rows in metrics:
        p.txt(2.7,top,title,bold=True,size=8.4)
        for label,metric,y in rows:
            p.txt(2.7,y,label,size=8.0)
            for j,sample in enumerate([POOLED,VISIBLE]):
                r=one(d["corr"],sample=sample,metric=metric)
                assert r.bootstrap_draws==r.spearman_boot_valid==1000
                p.interval(a,r.spearman_rho,y+(-.82 if j==0 else .82),
                           r.spearman_ci_low,r.spearman_ci_high,j,hollow=j==1)
    p.txt(3,94.1,"Spearman ρ",size=9.5)
    b=p.ax(119.1,22.4,36.5,57.9,(-.46,.56),(80.3,22.4))
    p.xaxis(b,[-.4,0,.4],"Standardized β")
    p.zero(b)
    for j,(sample,head,ys) in enumerate([(POOLED,19.5,[28,36,44]),(VISIBLE,53.4,[61.5,69.5,77.5])]):
        scale,r0=m2_scaling(d,sample)
        p.txt(92.4,head,f"{['Pooled','Wiki-visible'][j]} · n = {r0.N}",bold=True,color=p.c[j],size=8.4)
        for label,term,y in zip(["iNaturalist","IUCN threatened","IUCN endemic"],[INAT,TH,END],ys):
            r=one(d["model"],sample=sample,model="M2_dual_truth",term=term)
            p.txt(92.4,y,label,size=8.0)
            k=scale[term]
            for ci,dy,lw in [("HC3",-.7,.78),("spatial_block",.7,2.0)]:
                lo,hi=k*r["ci_low_"+ci],k*r["ci_high_"+ci]
                b.plot([lo,hi],[y+dy]*2,color=p.c[j],lw=lw,solid_capstyle="butt")
                if p.s.variant=="B" and ci=="spatial_block":
                    b.plot([lo,hi],[y+dy]*2,color=p.c[j],lw=4,alpha=.18,solid_capstyle="butt")
            b.plot(k*r.estimate,y,ls="none",marker=p.s.markers[j],ms=3.7,mew=.8,mec=p.c[j],
                   mfc="white" if j else p.c[j],zorder=4)
    p.txt(92.4,93.7,"95% CI · thin HC3 / bold 5° spatial blocks",size=7.6,color=MUTE)


SPECS = [("post_covid","2023–25"),("pre_covid","2019"),("covid","2020–22"),
         ("local_language","Local"),("non_english","Non-EN"),("language_breadth","Breadth"),
         ("confirmed_exact_articles_only","Exact"),("attention_per_km2","Per km²"),
         ("threatened_mammals","Mammals"),("threatened_birds","Birds"),
         ("threatened_amphibians","Amphib."),("museum_specimen_density","Museum")]


def figure3(p,d):
    p.header("a","Within-regime slopes",2.7,4.1,70.7)
    p.header("b","China’s visibility hurdle",75.5,4.1,81.2)
    p.key(4.1,11.5,"Threatened",0)
    p.key(31.1,11.5,"Cableway",1,True)
    first,last=19.8,38.3
    a=rows_axis(p,23,48,first,last,5,(-3.3,5),[-2,0,2,4])
    p.zero(a)
    regimes=["China",REG[3],REG[0],REG[2],REG[1]]
    for i,regime in enumerate(regimes):
        p.txt(2.7,first+(last-first)*i/4,SHORT.get(regime,regime),size=8.0)
        for j,term in enumerate([TH,CABLE]):
            r=one(d["model"],sample=POOLED,model="M3_"+term,term=term+"*"+regime)
            p.interval(a,r.estimate,i+(-.18 if j==0 else .18),r.ci_low_spatial_block,
                       r.ci_high_spatial_block,j,hollow=j==1)
    wald=[one(d["model"],sample=POOLED,model="M3_"+v,term="China_minus_Europe_National_Park")
          for v in [TH,CABLE]]
    p.txt(2.7,46.9,"M3 · change in ln(1 + views)",size=8.0)
    p.txt(2.7,51.4,"China–Europe Wald P",size=7.65,bold=True)
    p.txt(2.7,55.0,f"Threatened {wald[0].p_spatial_block:.5f}   ·   Cableway {wald[1].p_spatial_block:.4g}",
          size=7.6,color=MUTE)
    p.details["wald_p"]=[r.p_spatial_block for r in wald]

    terms=[("5A/WHS status","is_5a_or_whs"),("Core cableway","has_cableway_core"),
           ("Tourism amenities","log_tourism_core"),("Ruggedness","log_elev_sd"),
           ("IUCN threatened",TH),("IUCN endemic",END)]
    first,last=19.4,39.7
    for i,(label,term) in enumerate(terms):
        p.txt(75.5,first+(last-first)*i/5,label,size=8.0)
    for j,(model,effect,sample,x,w,limits,ticks,k,head) in enumerate([
            ("M4_Stage1_Logit","average_marginal_effect","China_ALL_427",102.7,24.2,(-24,54),[-20,0,40],100,"Wiki visibility"),
            ("M4_Stage2_OLS","coefficient",CHINA,132.4,23.5,(-1.1,3.9),[-1,0,3],1,"Intensity")]):
        a=rows_axis(p,x,w,first,last,6,limits,ticks)
        p.zero(a)
        p.txt(x+w/2,11.2,head,ha="center",size=9.5)
        for i,(label,term) in enumerate(terms):
            r=one(d["model"],model=model,sample=sample,effect=effect,term=term)
            p.interval(a,k*r.estimate,i,k*r.ci_low_spatial_block,k*r.ci_high_spatial_block,
                       j,hollow=j==1)
        p.txt(x+w/2,15.2,f"{int(r.N)}/{int(r.n_frame)} fitted",size=7.5,ha="center",color=MUTE)
        p.txt(x+w/2,49,["AME (pp)","ln(1 + views)"][j],ha="center",size=9.5)
    p.txt(75.5,55,f"M4 · {d['audit']['groups']['China_ALL_427']} national nature reserves",size=7.7,color=MUTE)

    p.header("c","Sensitivity to specification",2.7,61.3,154.2)
    series=[(CHINA,"cableway","China visible · cableway"),(POOLED,"biodiversity","Pooled · biodiversity"),
            (CHINA,"biodiversity","China visible · biodiversity")]
    for j,(_,_,label) in enumerate(series):
        p.key([4,55,105][j],68.3,label,j,hollow=j==1)
    records=[(i,j,one(d["sens"],sample=s,focal=f,variant=v))
             for i,(v,_) in enumerate(SPECS) for j,(s,f,_) in enumerate(series)]
    lo=min(r.ci_low_spatial_block for _,_,r in records)
    hi=max(r.ci_high_spatial_block for _,_,r in records)
    a=p.ax(12.5,72,144.0,19.4,(-.5,len(SPECS)-.5),(math.floor(lo)-.3,math.ceil(hi)+.3))
    a.spines["left"].set_visible(True)
    a.set_yticks(np.arange(math.ceil(lo/2)*2,math.floor(hi/2)*2+1,2))
    a.tick_params(axis="y",length=2,pad=1.5,labelsize=8)
    a.set_ylabel("Slope",fontsize=9.5,labelpad=1.2)
    p.zero(a,vertical=False)
    for i,j,r in records:
        assert r.status=="estimated"
        p.interval(a,r.estimate,i+[-.19,0,.19][j],r.ci_low_spatial_block,r.ci_high_spatial_block,
                   j,hollow=j==1,vertical=True)
    for i,(_,label) in enumerate(SPECS):
        p.txt(12.5+(i+.5)*144/len(SPECS),94.0,label,ha="center",size=8.0)
    r=one(d["sens"],sample=POOLED,focal="biodiversity",variant="exclude_China")
    p.txt(2.7,99.7,f"Excluding China, pooled threatened slope {r.estimate:.2f} "
          f"[{signed(r.ci_low_spatial_block)}, {signed(r.ci_high_spatial_block)}].",size=7.65,color=MUTE)
    p.txt(156.5,103.2,"Whiskers show 5° × 5° spatial-block 95% CIs.",size=7.65,ha="right",color=MUTE)


def figure4(p,d):
    p.header("a","Explained variance",2.7,4.1,55.6)
    p.header("b","Core infrastructure",60,4.1,51.5)
    p.header("c","Gateway pressure",113.7,4.1,43.4)
    p.txt(2.7,12.3,"Share of explained R² (%)",size=9.5)
    p.txt(57.5,12.3,"R²",ha="right",bold=True,size=8.2)
    blocks=["objective_biodiversity","geography_accessibility","institutional_regime","commercial_infrastructure"]
    colors=(p.c[2],p.c[3],p.c[0],p.c[1])
    for i,(sample,label) in enumerate([(POOLED,"Global"),(CHINA,"China visible"),
                                        (NORTH,"North America"),(EUROPE,"Europe")]):
        y=22.3+i*11.1
        rs=[one(d["shap"],sample=sample,block=b) for b in blocks]
        assert np.isclose(sum(r.shapley_r2 for r in rs),rs[0].full_r_squared)
        assert np.isclose(sum(r.share_explained_pct for r in rs),100)
        p.txt(2.7,y-3.8,f"{label} ({int(rs[0].n_frame)})",size=8.05,bold=True)
        x=2.7
        for color,r in zip(colors,rs):
            w=43.4*r.share_explained_pct/100
            p.rect(x,y-1.85,w,3.7,color,z=0)
            srgb=np.array(to_rgb(color))
            lum=np.dot(np.where(srgb<=.04045,srgb/12.92,((srgb+.055)/1.055)**2.4),[.2126,.7152,.0722])
            if r.share_explained_pct>=10:
                p.txt(x+w/2,y,f"{r.share_explained_pct:.0f}",ha="center",size=7.55,
                      color="white" if lum<.18 else "#101820")
            x+=w
        p.txt(57.5,y,f"{rs[0].full_r_squared:.3f}",ha="right",size=7.7)
    for i,(label,color) in enumerate(zip(["Objective biodiversity","Geography and access",
                                         "Institutional regime","Commercial infrastructure"],colors)):
        y=66+i*5.3
        p.rect(2.7,y-1.15,2.3,2.3,color,z=0)
        p.txt(6.7,y,label,size=7.8)
    p.txt(2.7,92,"Exact four-block Shapley shares",size=7.6,color=MUTE)
    regimes=[REG[j] for j in (4,3,0,5,1,2)]
    first,last=24.4,74.4
    a=rows_axis(p,60.5,28.5,first,last,len(regimes),(-2.0,44),[0,20,40])
    p.txt(60,12.3,"Cableways (%)",size=9.5)
    p.txt(109.5,12.3,"Hotels¹",size=8.15,bold=True,ha="right")
    c=rows_axis(p,114.3,30.6,first,last,len(regimes),(-.4,16.5),[0,5,10,15])
    p.txt(135,12.3,"Core to 0–5 km ring",ha="center",size=8.2)
    p.txt(156.5,17.2,"Δ HFP",ha="right",size=8,bold=True)
    for i,key in enumerate(regimes):
        y=first+(last-first)*i/5
        pct=100*one(d["reg"],sample=key,metric="has_cableway_core")["mean"]
        hotel=one(d["reg"],sample=key,metric="osm_core_tourism_hotel_resort")["mean"]
        scenic=100*d["pa"].loc[d["pa"].subregion_regime.eq(key),"osm_core_scenic_cableway_ways"].gt(0).mean()
        p.txt(60,y-3.7,SHORT[key],bold=True,size=8.0)
        a.plot([0,pct],[i,i],lw=1.5 if p.s.variant=="C" else 1,color=p.c[0])
        a.plot(pct,i,marker=p.s.markers[0],ms=3.7,mew=.8,mec=p.c[0],mfc=p.c[0],ls="none")
        if not np.isclose(pct,scenic):
            a.plot(scenic,i,marker="|",ms=5.5,mew=1.15,color=INK)
            p.details["scenic_europe"]=scenic
        p.txt(95.8,y,f"{pct:.1f}",ha="right",color=p.c[0],size=7.8)
        p.txt(109.5,y,f"{hotel:.2f}",ha="right",size=7.8)
        r=one(d["edge"],effect="paired_summary",sample=key,metric="human_footprint")
        c.plot([r.core_mean,r.gateway_mean],[i,i],color=p.c[2],lw=1.35)
        for v,fill in [(r.core_mean,"white"),(r.gateway_mean,p.c[2])]:
            c.plot(v,i,marker="o",ms=4,mfc=fill,mec=p.c[2],mew=.85,ls="none",zorder=3)
        p.txt(156.5,y,signed(r.delta_mean),size=7.8,ha="right",color=p.c[2])
    r=one(d["edge"],effect="paired_summary",sample=POOLED,metric="human_footprint")
    p.txt(60,86,"¹ Mean hotels and resorts per core.",size=7.5)
    p.txt(60,90.0,f"Scenic subset in Europe {p.details['scenic_europe']:.1f}%.",size=7.5,color=MUTE)
    p.txt(113.7,86.0,"2024 Human Footprint",size=9.5)
    p.txt(113.7,91,"Open core / filled gateway",size=7.5,color=MUTE)
    p.txt(156.5,96.1,f"Higher at edge in {100*r.fraction_gateway_gt_core:.1f}% of pairs · Δ {signed(r.delta_mean)}",
          size=7.4,ha="right",color=p.c[2])


def inside(outer, inner):
    # Floating-point transforms of an exact frame edge can differ by ~1e-12 pixels.
    e=1e-6
    return (inner.x0>=outer.x0-e and inner.x1<=outer.x1+e and
            inner.y0>=outer.y0-e and inner.y1<=outer.y1+e)


def bounds(points, padding=0):
    xy=np.asarray(points).reshape(-1,2)
    assert len(xy) and np.isfinite(xy).all()
    return Bbox.from_extents(*xy.min(axis=0),*xy.max(axis=0)).padded(padding)


def layout_audit(p):
    fig=p.fig
    fig.canvas.draw()
    renderer=fig.canvas.get_renderer()
    visible=[]
    for t in fig.findobj(Text):
        if t.get_visible() and t.get_text().strip():
            b=t.get_window_extent(renderer)
            if b.width and b.height:
                visible.append((t.get_text(),b))
    errors=[]
    for label,b in visible:
        if not inside(fig.bbox,b):
            errors.append(f"text outside page: {label}")
    for (label,b),(other,c) in itertools.combinations(visible,2):
        if b.overlaps(c):
            errors.append(f"text overlap: {label!r} / {other!r}")
    tested=0
    def check(outer, b, desc):
        nonlocal tested
        tested+=1
        if not inside(outer,b):
            errors.append(f"ink outside {desc}: {b.bounds}")
    px=fig.dpi/72
    for a in fig.axes:
        outer=a.get_window_extent(renderer)
        for line in a.lines:
            verts=line.get_transform().transform(line.get_path().vertices)
            if line.get_gid()=="reference":
                check(outer,bounds(verts),"zero reference")
                continue
            marker=line.get_marker()
            radius=line.get_linewidth()/2 if line.get_linestyle()!="None" else 0
            if marker not in (None,"None","", " "):
                # Matplotlib's D marker is a square rotated through 45 degrees.
                radius=max(radius,line.get_markersize()*(.71 if marker=="D" else .5)+line.get_markeredgewidth()/2)
            check(outer,bounds(verts,radius*px),f"axes {a._layout_mm} line {line.get_data()!s:.130}")
        for c in a.collections:
            if c.get_gid()=="basemap":
                # Country strokes are cropped at the cartographic neatline by design.
                for path in c.get_paths():
                    check(outer,bounds(c.get_transform().transform(path.vertices)),"map frame")
            elif isinstance(c,PathCollection):
                q=c.get_offset_transform().transform(c.get_offsets())
                marker=c.get_paths()[0].get_extents()
                half=max(np.abs(marker.extents))*np.sqrt(c.get_sizes()).max()+max(c.get_linewidths())/2
                check(outer,bounds(q,half*px),"map symbols")
            elif isinstance(c,(LineCollection,PolyCollection)):
                for path in c.get_paths():
                    check(outer,bounds(c.get_transform().transform(path.vertices),max(c.get_linewidths())*px/2),
                          "ribbon or leader")
            else:
                raise TypeError(type(c))
        for patch in a.patches:
            check(outer,patch.get_window_extent(renderer),"polygon or distribution")
    for artist in fig.artists:
        if isinstance(artist,(Rectangle,Line2D)):
            check(fig.bbox,artist.get_window_extent(renderer),"page")
    if errors:
        raise ValueError("\n".join(dict.fromkeys(errors)))
    return len(visible),tested


def aux_snapshot():
    def failed(exc):
        raise exc
    return {os.path.join(root,name) for root,_,names in os.walk(CACHE,onerror=failed,followlinks=False)
            for name in names if name.lower().endswith(".aux.xml")}


def verify_pair(p,png,pdf):
    with Image.open(png) as img:
        img.load()
        dims=img.size
        assert img.mode=="RGB" and all(abs(v-600)<.02 for v in img.info["dpi"])
        assert dims==(round(WIDTH*600/25.4),round(p.h*600/25.4))
    with fitz.open(pdf) as doc:
        assert len(doc)==1
        page=doc[0]
        box_pt=page.mediabox
        assert abs(box_pt.width-WIDTH*72/25.4)<.01 and abs(box_pt.height-p.h*72/25.4)<.01
        assert not page.get_images(full=True) and not page.get_image_info()
        for xref in range(1,doc.xref_length()):
            assert doc.xref_get_key(xref,"Subtype")[1]!="/Image"
        fonts=page.get_fonts(full=True)
        assert fonts and all(x[1]=="ttf" and x[2]=="Type0" for x in fonts),fonts
        assert page.get_text().strip()
        pix=page.get_pixmap(matrix=fitz.Matrix(1.5,1.5),alpha=False)
        assert np.frombuffer(pix.samples,np.uint8).std()>10
    for f in [png,pdf]:
        result=subprocess.run(["icacls",str(f),"/verify"],capture_output=True,check=True)
        assert result.stdout.strip() and not result.stderr.strip(),result
    return dims,box_pt


def receipt(records, before, after, d):
    findings=records[0]["details"]
    p=one(d["pair"],group_a=REG[4],group_b=REG[5],metric="views_2325_zero")
    wald=next(r["details"]["wald_p"] for r in records if r["number"]==3)
    fits=[one(d["model"],sample=s,model="M2_dual_truth",term=INAT) for s in (POOLED,VISIBLE)]
    hurdle=[one(d["model"],model=m,effect=e,term=TH) for m,e in
            [("M4_Stage1_Logit","average_marginal_effect"),("M4_Stage2_OLS","coefficient")]]
    complete=[one(d["shap"],sample=s,block="objective_biodiversity").N for s in (POOLED,CHINA,NORTH,EUROPE)]
    core=one(d["reg"],sample=REG[3],metric="has_cableway_core")["mean"]*100
    scenic=next(r["details"]["scenic_europe"] for r in records if r["number"]==4)
    paired=one(d["edge"],effect="paired_summary",sample=POOLED,metric="human_footprint")
    lines=[
        "# Step 5 · Publication figure verification",
        "",
        f"All {len(records)} candidates passed. The {2*len(records)} files were written directly to their final paths and passed individual Windows ACL verification.",
        "",
        "| Candidate | Print size (mm) | RGB pixels at 600 dpi | PDF points | Image objects | Text labels | Text overlaps | Text off page | Ink checks | Ink clipped | ACL passes |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in records:
        n,v=r["number"],r["variant"]
        w,h=r["pixels"]
        lines.append(f"| Fig {n}{v} | {WIDTH} × {HEIGHT[n]} | {w} × {h} | {r['width_pt']:.3f} × {r['height_pt']:.3f} | 0 | {r['labels']} | 0 | 0 | {r['ink']} | 0 | 2/2 |")
    lines += ["","## Editorial selection at manuscript width","",
        "| Figure | Preferred candidate | Print-scale observation |",
        "|---|---|---|",
        "| 1 | B | The teal and terracotta medians distinguish richness and attention, and the three regional fits have distinct colors, markers and line patterns. |",
        "| 2 | A | Open diamonds and capped intervals keep the visible cohort legible alongside the pooled estimates, including when printed in grayscale. |",
        "| 3 | C | The facet strips separate the interaction, hurdle and sensitivity models. Square and diamond markers remain distinct along the stability strip. |",
        "| 4 | B | The four Shapley colors separate narrow segments. Matching teal values and stems identify cableway prevalence alongside the hotel counts. |",
        "","## Verification","",
        "The renderer checked every pair of visible text bounding boxes at both 150 and 600 dpi. It checked the canvas, axes, data strokes, marker extents, interval endpoints and confidence envelopes. Country shapes were intersected with the map frame. Cartographic borders and zero lines meet the frame intentionally.",
        "",
        "Each PDF passed a page-box check, a full PDF object-subtype scan, image-resource and inline-image checks, embedded TrueType checks, text extraction and a page render. Each PNG decoded as opaque RGB with horizontal and vertical 600 dpi metadata.",
        "",
        f"The read-only cache inventory contained {len(before)} PAM sidecars before rendering and {len(after)} afterward. The set difference contained {len(after-before)} additions and {len(before-after)} removals. Only the Natural Earth 1:50m country vector layer was opened for cartography. GDAL PAM and PROJ networking were disabled.",
        "",
        "## Reading the panels","",
        f"- **Figure 1.** All {findings['map_ids']} finite global CADI records are represented exactly once, including {findings['outlying']} in the outlying-sites locator. Continental views use local Lambert azimuthal equal-area projections. The locator uses Equal Earth. Small offsets separate crowded centroids, with fine leaders for displacements above 0.23 mm. The largest displacement was {findings['max_shift_mm']:.2f} mm. Positive CADI indicates attention deficit. Regional associations use complete pairs, equal-count quantile bins with tied cuts collapsed, raw-pair OLS and pointwise 95% mean-response t intervals. Labels give the audited Spearman correlations to four decimals. Regime displays use medians and quartiles on the plotted scale. Table 1b gives the 5A/WHS versus strict-reserve attention comparison (exact Mann–Whitney P = {p.p_mw_exact:.6g}).",
        f"- **Figure 2.** Global and Wiki-visible labels give eligible frames. Each correlation uses its available pairs and 1,000 valid paired bootstrap draws. M2 uses {fits[0].N} pooled and {fits[1].N} visible complete cases. Each coefficient and both audited interval endpoints are multiplied by SD(predictor)/SD(outcome) on the corresponding hash-verified estimation sample. Controls are area, travel time, harmonized ADM2 GDP, elevation, ruggedness, absolute latitude, core Human Footprint and country fixed effects. The aligned HC3 and 5° spatial-block whiskers are vertically separated so that both remain visible.",
        f"- **Figure 3.** Pooled M3 reports separate North American regimes. The cableway predictor denotes any core or 0–5 km gateway cableway. The one-df, spatial-block Wald P values for China minus Europe are {wald[0]:.16g} for threatened richness and {wald[1]:.16g} for cableways. M4 reports extensive-margin AMEs in percentage points and intensive-margin ln(1 + views) coefficients. The {hurdle[0].n_frame} and {hurdle[1].n_frame} eligible reserves yield {hurdle[0].N} and {hurdle[1].N} complete cases. The stability strip shows twelve specifications with 95% spatial-block intervals. The final four replace total threatened richness with the named taxon or museum-specimen density. The leave-China-out pooled contrast is printed separately.",
        f"- **Figure 4.** Segment labels are percentages of full-model explained variance. Cohort labels give eligible frames. Complete cases in display order are {', '.join(map(str,complete))}. Core infrastructure uses the audited all-cableway indicator, which gives {core:.1f}% in Europe. The stricter scenic-way field gives {scenic:.1f}% there and the same shares as the broader indicator in the other five regimes. Hotel counts are means per core. Footprint summaries use matched core–gateway observations, including {paired.N} pairs overall.",
        "",
        "All nine frozen CSV hashes matched the values in the metrics JSON. Figure styles follow the local style provenance. The rendering script requires the designated local analysis environment and the public-domain Natural Earth shapefile."]
    path=next((ROOT/"07_audit_and_replication").glob("*step5_figures_receipt.md"),None)
    if path is None:
        previous=next((ROOT/"07_audit_and_replication").glob("*step4_econometrics_receipt.md"))
        path=previous.with_name(previous.name.replace("step4_econometrics","step5_figures"))
    path.write_text("\n".join(lines)+"\n",encoding="utf-8")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout-only",action="store_true",help="verify every layout without exporting")
    args=parser.parse_args()
    matplotlib.rcParams.update({"pdf.fonttype":42,"ps.fonttype":42,"font.family":"Arial",
        "font.size":8,"axes.edgecolor":MUTE,"axes.linewidth":.55,"xtick.color":MUTE,
        "ytick.color":MUTE,"axes.labelcolor":INK,"text.color":INK,"xtick.labelsize":8,"ytick.labelsize":8,
        "savefig.bbox":None,"savefig.transparent":False,"path.simplify":False,
        "axes.unicode_minus":True,"pdf.compression":7})
    d=load_inputs()
    before=set() if args.layout_only else aux_snapshot()
    records=[]
    problems=[]
    for n,build in enumerate([figure1,figure2,figure3,figure4],1):
        for v,style in STYLES.items():
            p=Page(n,style)
            try:
                build(p,d)
                low=layout_audit(p)
                p.fig.set_dpi(600)
                labels,ink=layout_audit(p)
                assert low==(labels,ink)
                if not args.layout_only:
                    png,pdf=[OUT/f"Fig{n}_variant_{v}.{ext}" for ext in ("png","pdf")]
                    p.fig.savefig(png,dpi=600,facecolor="white")
                    p.fig.savefig(pdf,facecolor="white",metadata={"Creator":"Protected-area figure series",
                                  "Producer":"Matplotlib","CreationDate":None,"ModDate":None})
                    dims,mb=verify_pair(p,png,pdf)
                    records.append(dict(number=n,variant=v,pixels=dims,width_pt=mb.width,height_pt=mb.height,
                                        labels=labels,ink=ink,details=p.details))
                print(f"Fig{n}{v} passed: {labels} labels, {ink} ink extents",flush=True)
            except ValueError as exc:
                print(f"Fig{n}{v}: {exc}",flush=True)
                problems.append(f"Fig{n}{v}")
            finally:
                plt.close(p.fig)
    if problems:
        raise RuntimeError("Failed layouts: "+", ".join(problems))
    if not args.layout_only:
        after=aux_snapshot()
        assert not (after-before),after-before
        assert len(records)==12
        receipt(records,before,after,d)


if __name__=="__main__":
    main()
