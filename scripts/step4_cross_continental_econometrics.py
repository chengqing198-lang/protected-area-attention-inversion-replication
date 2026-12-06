"""Construct the protected-area panel and reproduce the Step 4 estimates offline."""
import os
os.environ["GDAL_PAM_ENABLED"] = "NO"
for _thread_var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
                    "NUMEXPR_NUM_THREADS", "BLIS_NUM_THREADS"):
    os.environ[_thread_var] = "1"

import sys
sys.dont_write_bytecode = True
import hashlib
import importlib.util
import itertools
import json
import math
import subprocess
import warnings
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "04_results_tables"
PYTHON = Path(sys.executable)
if Path(sys.executable).resolve() != PYTHON:
    raise RuntimeError(f"Run with {PYTHON}")
INPUTS = [ROOT / "01_catalog_and_polygons" / "master_pa_catalog_v1.csv"] + [
    ROOT / "02_raw_public_metrics" / f"{s}.csv" for s in (
        "pa_objective_biodiversity_and_covariates_726", "pa_multilingual_attention_456",
        "pa_subnational_gdp_2022_726", "pa_osm_commercialization_and_wb_gdp_726",
        "pa_gbif_core_vs_gateway_726")]
FILES = dict(panel="master_cross_continental_pa_panel_726", desc="table1_regime_summary_and_tests",
             pairs="table1b_key_pairwise_tests", corr="table2_dual_truth_correlations",
             models="table3_multivariate_ols_hurdle_and_interactions",
             shapley="table3b_variance_decomposition", spill="table4_core_vs_gateway_spillovers",
             robust="table5_robustness_sensitivity_battery", atlas="table6_priority_attention_deficit_atlas")
JSON_NAME = "summary_key_findings_metrics.json"
ALLOWED = {OUT / (s + ".csv") for s in FILES.values()} | {
    OUT / (FILES["panel"] + ".parquet"), OUT / JSON_NAME}

def io_guard(event, args):
    if event == "open" and isinstance(args[0], (str, bytes)):
        path, mode, flags = args
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            if Path(os.fsdecode(path)).resolve() not in ALLOWED:
                raise PermissionError(f"Output outside the Step 4 file list: {path}")
    if event in {"os.rename", "os.remove", "os.rmdir", "os.mkdir", "socket.connect", "socket.getaddrinfo"}:
        raise PermissionError(f"Unavailable in this offline analysis: {event}")

sys.addaudithook(io_guard)
import numpy as np
import pandas as pd
import scipy
from scipy import stats
from scipy.special import expit
import statsmodels
import statsmodels.api as sm
from threadpoolctl import threadpool_limits
PARQUET = next((m for m in ("pyarrow", "fastparquet") if importlib.util.find_spec(m)), None)
if PARQUET:
    __import__(PARQUET)

SEED = 20261206
BOOT = 1000
PERMS = 9999
Y = "log_views_2325"
TH, EN, VT = ["z_iucn_" + s for s in ("threatened","endemic","vertebrates")]
CABLE = "has_cableway_core_or_gw5km"
SPEC = "log_core_gbif_specimen_per_km2"
INAT = "log_core_gbif_inat_per_km2"
HFP = "hfp2024_core_mean"
GEO = ["log_area_km2", "log_travel_time_min", "log_gdp_adm2_2022", "elev_core_mean_m",
       "log_elev_sd", "abs_lat"]
CTRL = GEO + [HFP]
PART = ["log_area_km2","log_travel_time_min","log_gdp_adm2_2022","abs_lat"]
CN5, STRICT, US, REF, CAN, EU = ("China_5A_WHS_Reserve","China_Strict_NNR","US_National_Park",
                                  "US_Refuge_Monument_Wilderness","Canada_National_Park","Europe_National_Park")
GROUPS = ["ALL_726","WIKI_456","China_ALL_427","China_Wiki_157","China_Strict_Wiki_128",
          "China_5A_WHS_37","North_America_162","US_National_Park_64","US_Refuge_Wilderness_55",
          "Canada_National_Park_43","Europe_National_Park_137"]
VIEWS = dict(views_2325_zero="all_lang_views_2023_2025", views_1925_zero="all_lang_views_2019_2025",
             views_2019_zero="all_lang_views_2019_precovid",views_covid_zero="all_lang_views_2020_2022_covid",
             local_views_2325_zero="local_lang_views_2023_2025",non_en_views_2325_zero="non_en_views_2023_2025",
             en_views_2325_zero="en_views_2023_2025",n_wiki_langs_zero="n_wiki_langs_total")
BIO = ["iucn_vertebrates_mean","iucn_threatened_mean","iucn_endemic_mean"]
DESC = ["views_2325_zero","views_2325_positive"] + BIO + ["core_gbif_human_obs","core_gbif_inat",
        "core_gbif_preserved_specimen",HFP,"hfp2024_core_intact_share","hfp2024_edge_gradient",
        "has_cableway_core",CABLE,"osm_core_tourism_total","osm_core_tourism_hotel_resort",
        "travel_time_50k_core_mean_min","gdp_pc_ppp_harmonized","elev_core_sd_m","cadi_global"]
def generator(*key):
    token = hashlib.sha256("|".join(map(str,key)).encode()).digest()
    return np.random.default_rng([SEED, int.from_bytes(token[:8],"little")])

def zscore(s):
    return (s - s.mean()) / s.std(ddof=0)

def cadi(d):
    return zscore((zscore(d[BIO[1]]) + zscore(d[BIO[2]])) / 2) - zscore(d[Y])

def panel():
    source = [pd.read_csv(p, encoding="utf-8-sig").set_index("pa_id") for p in INPUTS]
    assert all(f.index.is_unique and not f.index.hasnans for f in source)
    d = source[0].copy()
    assert len(d) == 726 and not d.index.hasnans and d.has_wiki.sum() == 456
    for i, f in enumerate(source[1:],1):
        expected = d.index[d.has_wiki] if i == 2 else d.index
        assert not f.index.hasnans and set(expected) == set(f.index)
        shared = d.columns.intersection(f.columns)
        pd.testing.assert_frame_equal(d.loc[f.index,shared], f[shared],check_dtype=False)
        d = d.join(f.drop(columns=shared), how="left",validate="one_to_one")
        assert d.index.equals(source[0].index)
    audit = {}
    raw_gbif = [k for k in source[-1] if "_gbif_" in k]
    audit["negative_gbif_counts_by_field"] = (d[raw_gbif] < 0).sum().to_dict()
    d[raw_gbif] = d[raw_gbif].mask(d[raw_gbif] < 0)
    d = d.copy()
    for t in ("human_obs","inat"):
        core, outer, ring = [d[k+"_gbif_"+t] for k in ("core","outer5km","gateway5km_ring")]
        ok = core.notna() & outer.notna() & (outer >= core) & ring.eq(outer-core)
        d["gbif_valid_ring_"+t] = ok
        audit[t+"_reported_rings_with_invalid_components"] = int((ring.notna() & ~ok).sum())
        d["gw5km_gbif_"+t+"_per_km2"] = ring.where(ok) / d.gateway_ring_area_km2
    assert (d.area_km2 > 0).all() and (d.gateway_ring_area_km2 > 0).all()
    for t, name in [("human_obs","human_obs"),("inat","inat"),("ebird","ebird"),("preserved_specimen","specimen")]:
        d[f"core_gbif_{name}_per_km2"] = d["core_gbif_"+t] / d.area_km2
    for k in [k for k in d if k.endswith("_per_km2")]:
        d["log_"+k] = np.log1p(d[k])
    d["gbif_gw_to_core_density_logratio"] = np.log((d.gw5km_gbif_human_obs_per_km2+0.01) /
                                                   (d.core_gbif_human_obs_per_km2+0.01))
    d["inception_year_clean"] = d.inception_year.combine_first(d.wd_inception_year)
    adm = d.subnational_adm2_gdp_pc_ppp_2022_core
    d["gdp_pc_ppp_harmonized"] = adm.combine_first(d.national_gdp_pc_ppp_2023)
    d["gdp_source"] = np.where(adm.notna(),"ADM2_2022","national_2023")
    assert adm.count() == 725 and d.gdp_pc_ppp_harmonized.gt(0).all()
    d["country_analysis"] = d.country.mask(d.country.isna() & d.subregion_regime.eq(US),"United States")
    assert d.country_analysis.notna().all()
    for name,k in VIEWS.items():
        assert d.loc[d.has_wiki,k].ge(0).all() and d.loc[~d.has_wiki,k].isna().all()
        d[name] = d[k].where(d.has_wiki,0).astype("int64")
        d["log_"+name] = np.log1p(d[name])
    d[Y] = d.log_views_2325_zero
    d["views_2325_positive"] = d.views_2325_zero.where(d.views_2325_zero.gt(0))
    d["log_attention_density"] = np.log1p(d.views_2325_zero/d.area_km2)
    d["log_area_km2"] = np.log(d.area_km2)
    d["log_gdp_adm2_2022"] = np.log(d.gdp_pc_ppp_harmonized)
    d["abs_lat"] = d.lat.abs()
    for name,k in {"log_travel_time_min":"travel_time_50k_core_mean_min","log_elev_sd":"elev_core_sd_m",
                   "log_tourism_core":"osm_core_tourism_total","log_hotels_core":"osm_core_tourism_hotel_resort",
                   "log_trail_km":"osm_core_hiking_trail_km","log_road_km":"osm_core_major_road_km"}.items():
        d[name] = np.log1p(d[k])
    d["spatial_block_5deg"] = [f"{math.floor(a/5)}_{math.floor(b/5)}" for a,b in zip(d.lat,d.lon)]
    d["is_5a_or_whs"] = (d.is_5a | d.is_whs).astype(int)
    for raw,name in zip(BIO,[VT,TH,EN]):
        d[name] = zscore(d[raw])
    for taxon in ("mammals","birds","amphibians"):
        d["z_threatened_"+taxon] = zscore(d[f"iucn_{taxon}_threatened_mean"])
    d["z_bio_conservation"] = (d[TH]+d[EN])/2
    d["z_bio_cons_std"] = zscore(d.z_bio_conservation)
    d["z_log_views_2325"] = zscore(d[Y])
    d["cadi_global"] = d.z_bio_cons_std - d.z_log_views_2325
    d["cadi_within_wiki456"] = cadi(d.loc[d.has_wiki])
    for _,r in d.groupby("region"):
        d.loc[r.index,"cadi_within_region"] = cadi(r)
    d["slope_group"] = d.subregion_regime.replace({CN5:"China", STRICT:"China"})
    assert len(d) == d.index.nunique() == 726
    assert not (d[raw_gbif] < 0).any().any() and not np.isinf(d.select_dtypes("number")).any().any()
    assert d.loc[~d.has_wiki,list(VIEWS)].eq(0).all().all()
    audit.update(gdp_fallback_ids=d.index[adm.isna()].tolist(),
                 country_derived_from_us_regime=d.index[d.country.isna()].tolist(),
                 linked_zero_postcovid=int((d.has_wiki & d.views_2325_zero.eq(0)).sum()),
                 repeated_centroids_beyond_first=int(d.duplicated(["lat","lon"]).sum()),
                 repeated_osm_polygon_sources_beyond_first=int(d.loc[d.region.ne("China"),"polygon_source"].duplicated().sum()))
    return d, audit

def samples(d):
    cn = d.region.eq("China")
    reg = d.subregion_regime
    masks = [d.index.notna(),d.has_wiki,cn,cn & d.has_wiki,
             reg.eq(STRICT)&d.has_wiki, reg.eq(CN5), d.region.eq("North_America"),reg.eq(US),reg.eq(REF),
             reg.eq(CAN),reg.eq(EU)]
    groups = {k:d.loc[m] for k,m in zip(GROUPS,masks)}
    assert [len(g) for g in groups.values()] == [726,456,427,157,128,37,162,64,55,43,137]
    return groups

def descriptives(d,groups):
    labels = {**{k:groups[k] for k in GROUPS[:2]},**dict(tuple(d.groupby("region"))),
              **dict(tuple(d.groupby("subregion_regime"))),
              "China_Strict_Wiki_Visible":groups[GROUPS[4]],
              "China_Strict_Wiki_Invisible":d.loc[d.subregion_regime.eq(STRICT)&~d.has_wiki]}
    rows = []
    for label,sub in labels.items():
        for k in DESC:
            x = sub[k].dropna()
            q = x.quantile([.25,.5,.75])
            rows.append(dict(sample=label,N=len(sub),has_wiki_pct=100*sub.has_wiki.mean(),metric=k,
                             n_valid=len(x),mean=x.mean(),median=q[.5],q25=q[.25],q75=q[.75],iqr=q[.75]-q[.25]))
    return pd.DataFrame(rows)


def exact_rank_p(values, selected):
    """Conditional two-sided rank-sum probability, including observed ties.

    dp[k,s] counts label assignments selecting k observations with rank sum s
    above the minimum attainable sum for k. Truncate only unreachable tails.
    All counts are nonnegative, accumulated in double precision.
    """
    selected = np.asarray(selected, bool)
    n = len(values)
    if selected.sum() > n//2:
        selected = ~selected
    m = int(selected.sum())
    if not 0 < m < n:
        return np.nan
    scores = np.rint(2*stats.rankdata(values)).astype(np.int64)
    if scores.max() == scores.min():
        return 1.
    if scores[selected].mean() > scores.mean():
        scores = -scores
    scores -= scores.min()
    scores //= np.gcd.reduce(scores)
    observed = int(scores[selected].sum())
    a = np.sort(scores)
    cutoff = int(observed-a[:m].sum())
    if cutoff == 0:
        boundary = a[m-1]
        ways = math.comb(int((a==boundary).sum()),m-int((a<boundary).sum()))
        return min(1., 2*ways/math.comb(n,m))
    dp = np.zeros((m+1,cutoff+1))
    dp[0,0] = 1.
    # Descending cardinalities ensure that each labeled PA enters at most once.
    prefix = np.r_[0,np.cumsum(a)]
    for i,v in enumerate(a):
        for k in range(min(m,i+1),max(0,m-(n-i-1))-1,-1):
            if not k:
                continue
            shift = int(v-a[k-1])
            length = min(cutoff-shift, int(prefix[i]-prefix[i-(k-1)]-prefix[k-1]))+1
            if length > 0:
                dp[k,shift:shift+length] += dp[k-1,:length]
    denom = math.comb(n,m)
    p_lower = dp[m].sum()/denom
    p_upper = 1.-dp[m,:cutoff].sum()/denom
    return min(1.,2*min(p_lower,p_upper))

def pairwise(d):
    reg = d.subregion_regime
    cn = d.region.eq("China")
    masks = {k:reg.eq(k) for k in (CN5,STRICT,US,REF,EU)}
    masks.update(China_Wiki_Visible=cn&d.has_wiki,China_Wiki_Invisible=cn&~d.has_wiki)
    rows = []
    for a,b in [(CN5,STRICT),("China_Wiki_Visible","China_Wiki_Invisible"),(STRICT,US),
                (US,REF),(CN5,US),(CN5,EU)]:
        for k in DESC:
            x,y = (d.loc[masks[s],k].dropna().to_numpy(float) for s in (a,b))
            r = dict(group_a=a,group_b=b,metric=k,n_a=len(x),n_b=len(y))
            if min(len(x),len(y)):
                ranks = stats.rankdata(np.r_[x,y])
                u = ranks[:len(x)].sum()-len(x)*(len(x)+1)/2
                ratio_ok = k != "cadi_global" and k != "hfp2024_edge_gradient"
                r.update(mann_whitney_u=u,p_mw_exact=exact_rank_p(np.r_[x,y],np.arange(len(ranks))<len(x)),
                         cliffs_delta=2*u/(len(x)*len(y))-1,
                         mean_fold_a_over_b=x.mean()/y.mean() if ratio_ok and y.mean()>0 else np.nan,
                         median_fold_a_over_b=np.median(x)/np.median(y) if ratio_ok and np.median(y)>0 else np.nan)
                if min(len(x),len(y))>1 and (x.var()+y.var())>0:
                    t = stats.ttest_ind(x,y,equal_var=False)
                    r.update(welch_t=t.statistic,welch_df=t.df,welch_p=t.pvalue)
            rows.append(r)
    return pd.DataFrame(rows)

def rowcorr(x,y):
    x = x-x.mean(axis=-1,keepdims=True)
    y = y-y.mean(axis=-1,keepdims=True)
    den = np.sqrt((x*x).sum(axis=-1)*(y*y).sum(axis=-1))
    return np.divide((x*y).sum(axis=-1), den,out=np.full(den.shape,np.nan),where=den>1e-14)

def residual_rho(arr):
    # Shape: paired bootstrap replicates x parks x [attention, predictor, controls].
    ranks = stats.rankdata(arr,axis=1)
    ranks -= ranks.mean(axis=1,keepdims=True)
    xy, controls = ranks[:,:,:2], ranks[:,:,2:]
    res = xy - controls @ (np.linalg.pinv(controls) @ xy)
    ok = np.all(np.linalg.norm(res,axis=1) > 1e-8,axis=1)
    return np.where(ok,rowcorr(res[:,:,0],res[:,:,1]),np.nan)

def boot_corr(arr,rng,partial=False):
    vals = []
    n = len(arr)
    for first in range(0,BOOT,50):
        a = arr[rng.integers(0,n,(min(50,BOOT-first),n))]
        if partial:
            vals.append(residual_rho(a)[:,None])
        else:
            r = stats.rankdata(a,axis=1)
            l = np.log1p(a)
            vals.append(np.column_stack([rowcorr(r[:,:,0],r[:,:,1]),rowcorr(l[:,:,0],l[:,:,1])]))
    out = []
    for col in np.concatenate(vals).T:
        v = col[np.isfinite(col)]
        out.append((*np.quantile(v,[.025,.975]),len(v)) if len(v) else (np.nan,np.nan,0))
    return out

def exact_spearman_swaps(rx,ry):
    """Exact conditional randomization of Spearman's statistic using all PAs.

    With attention ranks fixed, pair lowest with highest (stable ties). Assign
    successive pairs cyclically to up to 32 groups. Each group's within-pair
    exchanges are simultaneous. Under independence each group action preserves
    the null. Count both absolute tails over the entire conditional orbit.
    """
    rx,ry = np.asarray(rx,dtype="int64"),np.asarray(ry,dtype="int64")
    order = np.argsort(rx,kind="stable")
    m = len(rx)//2
    left,right = order[:m],order[::-1][:m]
    shifts = (rx[left]-rx[right])*(ry[right]-ry[left])
    ng = min(32,m)
    delta = np.zeros(ng,dtype="int64")
    np.add.at(delta,np.arange(m)%ng,shifts)
    obs = int(rx@ry)
    orbit = 2**ng
    if obs==0:
        return 1.,orbit,orbit
    def subset_sums(a):
        sums = np.array([0],dtype="int64")
        for v in a:
            sums = np.r_[sums,sums+v]
        return sums
    a = obs+subset_sums(delta[:ng//2])
    b = np.sort(subset_sums(delta[ng//2:]))
    left_tail = np.searchsorted(b,-abs(obs)-a,side="right")
    right_tail = len(b)-np.searchsorted(b,abs(obs)-a,side="left")
    hits = int((left_tail+right_tail).sum())
    return hits/orbit,hits,orbit

def corr_table(groups):
    tracks = {"A_observer_dependent":[f"core_gbif_{t}{suffix}" for t in ("human_obs","inat","ebird")
                                      for suffix in ("","_per_km2")],
              "B_objective":BIO+["core_gbif_preserved_specimen","core_gbif_specimen_per_km2",
                                "hfp2024_core_intact_share",HFP],
              "commercialization_spectacle":["has_cableway_core",CABLE,"osm_core_tourism_total",
                              "osm_core_tourism_hotel_resort","elev_core_sd_m","travel_time_50k_core_mean_min"]}
    rows = []
    for label,sub in groups.items():
        for track,metrics in tracks.items():
            for k in metrics:
                cols = ["views_2325_zero",k]
                arr = sub[cols].dropna().to_numpy(float)
                r = dict(sample=label,track=track,metric=k,n_frame=len(sub),N=len(arr),
                         attention="views_2325_zero",bootstrap_draws=BOOT)
                if min(np.unique(v).size for v in arr.T) < 2:
                    rows.append(dict(r,status="constant")); continue
                x,y = arr.T
                rho,p = stats.spearmanr(x,y)
                pearson = stats.pearsonr(np.log1p(x),np.log1p(y))
                r.update(status="ok",spearman_rho=rho,spearman_p_asymptotic=p,
                         pearson_log_r=pearson.statistic,pearson_log_p=pearson.pvalue)
                for key,(lo,hi,nboot) in zip(("spearman","pearson_log"),boot_corr(arr,generator(label,k,"boot"))):
                    r.update({key+"_ci_low":lo,key+"_ci_high":hi,key+"_boot_valid":nboot})
                if len(np.unique(y)) == 2 or len(np.unique(x)) == 2:
                    binary,other = (y,x) if len(np.unique(y))==2 else (x,y)
                    ep = exact_rank_p(other,binary==binary.max())
                    r.update(spearman_p_exact=ep,spearman_p_unrestricted_exact=ep,
                             spearman_p=ep,p_method="exact_conditional_doubled_smaller_tail")
                else:
                    # Randomization is over PA labels, retaining all observed ties.
                    rx,ry = (2*stats.rankdata(v)-(len(v)+1) for v in (x,y))
                    target = abs(rx@ry)
                    rng = generator(label,k,"permutation")
                    hits = 0
                    for first in range(0,PERMS,200):
                        perm = rng.permuted(np.broadcast_to(ry,(min(200,PERMS-first),len(y))),axis=1)
                        hits += int(np.count_nonzero(np.abs(perm@rx)>=target))
                    mc = (hits+1)/(PERMS+1)
                    ci = stats.binomtest(hits,PERMS).proportion_ci()
                    ep,count,orbit = exact_spearman_swaps(rx,ry)
                    r.update(spearman_p=ep,spearman_p_exact=ep,
                             p_method="exact_conditional_grouped_pair_swaps_absolute_rho",
                             exact_extreme=count,exact_group_size=orbit,spearman_p_unrestricted_mc=mc,
                             permutation_draws=PERMS,permutation_extreme=hits,mc_tail_ci_low=ci.low,mc_tail_ci_high=ci.high)
                pa = sub[cols+PART].dropna().to_numpy(float)
                pr = residual_rho(pa[None,:,:])[0]
                r["partial_N"] = len(pa)
                r["partial_spearman_rho"] = pr
                if np.isfinite(pr):
                    rankc = np.linalg.matrix_rank(np.column_stack([np.ones(len(pa)),stats.rankdata(pa[:,2:],axis=0)]))
                    df = len(pa)-rankc-1
                    r["partial_p_t_approx"] = 2*stats.t.sf(abs(pr)*np.sqrt(df/max(1e-16,1-pr*pr)),df)
                    lo,hi,nboot = boot_corr(pa,generator(label,k,"partial_boot"),True)[0]
                    r.update(partial_ci_low=lo,partial_ci_high=hi,partial_boot_valid=nboot,partial_status="ok")
                else:
                    r["partial_status"] = "no_residual_variation_after_ranking_controls"
                rows.append(r)
    return pd.DataFrame(rows)


@lru_cache(maxsize=128)
def neighbors(coords):
    lat,lon = np.radians(np.asarray(coords)).T
    hav = (np.sin((lat[:,None]-lat)/2)**2 +
           np.cos(lat[:,None])*np.cos(lat)*np.sin((lon[:,None]-lon)/2)**2)
    dist = 12742.0176*np.arcsin(np.sqrt(np.clip(hav,0,1)))
    np.fill_diagonal(dist,np.inf)
    ix = np.argsort(dist,axis=1,kind="stable")[:,:8]
    w = 1/np.maximum(.001,np.take_along_axis(dist,ix,axis=1))
    return ix,w/w.sum(axis=1,keepdims=True)

def moran(res,sub,key):
    ix,w = neighbors(tuple(sub[["lat","lon"]].itertuples(index=False,name=None)))
    r = res-res.mean()
    denom = r@r
    if not denom:
        return np.nan,np.nan
    observed = float(np.sum(r[:,None]*w*r[ix])/denom)
    expected = -1/(len(r)-1)
    rng = generator("moran",*key)
    hits = 0
    for start in range(0,999,40):
        z = rng.permuted(np.broadcast_to(r,(min(40,999-start),len(r))),axis=1)
        perm = np.einsum("bi,ij,bij->b",z,w,z[:,ix])/denom
        hits += np.count_nonzero(abs(perm-expected)>=abs(observed-expected))
    return observed,(hits+1)/1000

def design(sub, predictors, factors=()):
    parts = [pd.Series(1.,index=sub.index,name="Intercept"),sub[list(predictors)].astype(float)]
    refs = {}
    for k in factors:
        ref = sub[k].value_counts().index[0]
        refs[k] = ref
        parts.extend(sub[k].eq(v).astype(float).rename(f"{k}[{v}]") for v in sorted(sub[k].unique()) if v!=ref)
    raw = pd.concat(parts,axis=1)
    x = raw.to_numpy(copy=True)
    means = x.mean(axis=0); means[0] = 0
    sd = x.std(axis=0); sd[sd==0] = 1
    x = (x-means)/sd
    # Preserve scientific terms first when a fixed-effect column is aliased.
    keep, basis = [], []
    for j in range(x.shape[1]):
        v = x[:,j].copy()
        for q in basis:
            v -= q*(v@q)
        size = np.linalg.norm(v)
        if size > 1e-8*np.sqrt(len(v)):
            basis.append(v/size); keep.append(j)
    omitted = raw.columns.difference(raw.columns[keep]).tolist()
    means,sd = means[keep],sd[keep]
    transform = np.diag(1/sd)
    transform[0,1:] = -means[1:]/sd[1:]
    return raw.iloc[:,keep], x[:,keep], transform, refs, omitted

def cluster_cov(infl, groups):
    idx, codes = np.unique(groups,return_inverse=True)
    g = len(idx); n,p = infl.shape
    accum = np.zeros((g,p))
    np.add.at(accum,codes,infl)
    return (accum.T @ accum)*(g/(g-1))*((n-1)/(n-p))

def fit(sub, sample, model, outcome, predictors, factors=(), kind="OLS",quantile=None,spatial=True):
    needed = list(dict.fromkeys([outcome,*predictors,*factors,"country_analysis","lat","lon","spatial_block_5deg"]))
    a = sub.dropna(subset=needed)
    raw,x,T,refs,alias = design(a,predictors,factors)
    names = list(raw.columns)
    y = a[outcome].to_numpy(float)
    n,p = x.shape
    assert n>p and np.linalg.matrix_rank(x)==p
    r2,adj,pseudo = np.nan,np.nan,np.nan
    method = kind
    inference_ok = True
    if kind=="Logit":
        result = sm.Logit(y,x).fit(disp=False,maxiter=300,tol=1e-10)
        assert result.mle_retvals["converged"]
        b = result.params
        mu = expit(x@b)
        err = y-mu
        w = mu*(1-mu)
        bread = np.linalg.inv(x.T@(x*w[:,None]))
        pseudo = result.prsquared
        score = err
    elif kind=="QuantReg":
        from scipy.optimize import linprog
        q = quantile
        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter("always")
            result = sm.QuantReg(y,x).fit(q=q,max_iter=5000,p_tol=1e-9)
        # The LP dual supplies an optimality certificate and scores at tied residuals.
        dual = linprog(-y,A_eq=x.T,b_eq=np.zeros(p),bounds=(q-1,q),method="highs")
        if not dual.success:
            raise RuntimeError(dual.message)
        def loss(b):
            resid = y-x@b
            return np.maximum(q*resid,(q-1)*resid).sum()
        b = result.params
        lp_beta = -dual.eqlin.marginals
        if np.max(abs(x@(b-lp_beta)))>1e-8 or captured:
            b = lp_beta
            method += "_LP_refined"
        assert abs(loss(b)+dual.fun) < 2e-6*(1+abs(dual.fun))
        err = y-x@b
        nullres = y-np.quantile(y,q)
        null_loss = np.maximum(q*nullres,(q-1)*nullres).sum()
        pseudo = 1-loss(b)/null_loss if null_loss>0 else np.nan
        if abs(pseudo)<1e-12:
            pseudo = 0.
        w = np.ones(n)
        score = dual.x
        # A mass of exact fitted values invalidates smooth-density quantile inference.
        inference_ok = np.isfinite(result.sparsity) and result.sparsity>0 and (np.abs(err)<1e-7).sum()<=p+1
        bread = np.linalg.inv(x.T@x)
    else:
        result = sm.OLS(y,x).fit()
        b,err = result.params,result.resid
        w = np.ones(n); score = err
        bread = np.linalg.inv(x.T@x)
        r2,adj = result.rsquared,result.rsquared_adj
    lever = w*np.sum((x@bread)*x,axis=1)
    unit = (x@bread)@T.T
    if kind=="QuantReg" and inference_ok:
        unit *= result.sparsity
    influ = unit*score[:,None]
    singleton = (1-lever)<1e-9
    safe = ~singleton
    infl3 = influ[safe]/(1-lever[safe,None])
    countries = a.country_analysis.to_numpy(str)
    blocks = a.spatial_block_5deg.to_numpy(str)
    nc,nb = len(np.unique(countries)),len(np.unique(blocks))
    cov = {"HC3":infl3.T@infl3,"spatial_block":cluster_cov(influ,blocks) if nb>=2 else None,
           "country":cluster_cov(influ,countries) if nc>=3 else None}
    mi,mp = moran(err,a,(sample,model,outcome)) if spatial else (np.nan,np.nan)
    meta = dict(sample=sample,model=model,outcome=outcome,estimator=method,quantile=quantile,
                n_frame=len(sub),N=n,n_excluded=len(sub)-n,n_parameters=p,n_countries=nc,n_spatial_blocks=nb,
                r_squared=r2,adj_r_squared=adj,pseudo_r_squared=pseudo,
                moran_i_k8=mi,moran_p_permutation=mp,n_unit_leverage=int(singleton.sum()),
                covariance_status="available" if inference_ok else "quantile_atom_or_undefined_density",
                predictors=" + ".join([*predictors,*factors]),reference_categories=json.dumps(refs,sort_keys=True),
                aliased_columns=" | ".join(alias),sample_ids_sha256=hashlib.sha256("\n".join(a.index).encode()).hexdigest())
    beta = T@b
    def report(term,estimate,contrast,effect="coefficient"):
        row = dict(meta,term=term,estimate=estimate,effect=effect)
        for label,variance in cov.items():
            if variance is None or not inference_ok:
                continue
            if label=="HC3" and singleton.any():
                # Deletion of a singleton makes only its own non-estimable contrasts undefined.
                load = unit@contrast
                if np.any(np.abs(load[singleton])>1e-8*max(1e-12,np.abs(load).max())):
                    row["HC3_status"] = "undefined_unit_leverage"
                    continue
            se = np.sqrt(max(0.,float(contrast@variance@contrast)))
            if se <= 1e-13*(1+abs(estimate)):
                row[label+"_status"] = "degenerate_variance"
                continue
            df = (nc-1 if label=="country" else nb-1 if label=="spatial_block" else
                  n-p if kind=="OLS" else np.inf)
            t = estimate/se
            pv = 2*stats.t.sf(abs(t),df)
            qcrit = stats.t.ppf(.975,df)
            row.update({f"se_{label}":se,f"stat_{label}":t,f"p_{label}":pv,
                        f"ci_low_{label}":estimate-qcrit*se,f"ci_high_{label}":estimate+qcrit*se,
                        f"df_{label}":df if np.isfinite(df) else None})
            if effect=="wald_slope_difference":
                row[f"wald_{label}"] = t*t
        return row
    ident = np.eye(p)
    rows = [report(k,beta[j],ident[j]) for j,k in enumerate(names)]
    if model=="M6_trail_road":
        contrast = ident[names.index("log_trail_km")]-ident[names.index("log_road_km")]
        rows.append(report("trail_minus_road",contrast@beta,contrast,"wald_slope_difference"))
    if kind=="Logit":
        obs = raw.to_numpy(float)
        for j,k in enumerate(names[1:],1):
            if set(np.unique(obs[:,j])) <= {0.,1.}:
                off = obs.copy(); off[:,j]=0
                on = obs.copy(); on[:,j]=1
                mu1,mu0 = expit(on@beta),expit(off@beta)
                ame = (mu1-mu0).mean()
                jac = (on*(mu1*(1-mu1))[:,None]-off*(mu0*(1-mu0))[:,None]).mean(axis=0)
            else:
                ame = beta[j]*w.mean()
                jac = ident[j]*w.mean()+beta[j]*((w*(1-2*mu))@obs)/n
            rows.append(report(k,ame,jac,"average_marginal_effect"))
    if model.startswith("M3_"):
        focal = model.removeprefix("M3_")
        for row in rows:
            if row["term"].startswith(focal+"*"):
                row["slope_group_N"] = int(a.slope_group.eq(row["term"].split("*",1)[1]).sum())
        for other in (EU,US):
            ka,kb = [f"{focal}*{v}" for v in ("China",other)]
            if ka in names and kb in names:
                contrast = ident[names.index(ka)]-ident[names.index(kb)]
                rows.append(report(f"China_minus_{other}",contrast@beta,contrast,"wald_slope_difference"))
    return rows

def main_models(groups):
    rows = []
    for s in GROUPS[:2]:
        sub = groups[s]
        for v in [TH,VT,EN,SPEC]:
            for lab,f,yr in [("M1a",[],[]),("M1b",["country_analysis"],[]),
                             ("M1c",["country_analysis"],["inception_year_clean"]),
                             ("M1a_year",[],["inception_year_clean"])]:
                rows.extend(fit(sub,s,lab+"_"+v,Y,[v,*CTRL,*yr],f))
        rows.extend(fit(sub,s,"M2_dual_truth",Y,[INAT,TH,EN,*CTRL],["country_analysis"]))
        for v in [TH,VT,EN,CABLE]:
            d = sub.copy()
            interactions = []
            for group in ("China",US,REF,CAN,EU):
                k = f"{v}*{group}"
                d[k] = d[v]*d.slope_group.eq(group)
                interactions.append(k)
            rows.extend(fit(d,s,"M3_"+v,Y,[*interactions,*CTRL],["slope_group","country_analysis"]))
    predictors = [TH,EN,"is_5a_or_whs","has_cableway_core","log_tourism_core","log_elev_sd",
                  "log_area_km2","log_travel_time_min","log_gdp_adm2_2022",HFP,"inception_year_clean"]
    for model,s,y,kind in [("M4_Stage1_Logit",GROUPS[2],"has_wiki","Logit"),
                           ("M4_Stage2_OLS",GROUPS[3],Y,"OLS"),("M4_AllChina_OLS",GROUPS[2],Y,"OLS")]:
        rows.extend(fit(groups[s],s,model,y,predictors,kind=kind))
    ext = groups[GROUPS[0]].loc[lambda a:a.log_trail_km.notna() & a.log_road_km.notna()]
    assert len(ext)==297 and ext.region.ne("China").all()
    rows.extend(fit(ext,"NA_Europe_OSM_297","M6_trail_road",Y,["log_trail_km","log_road_km",
                    "has_cableway_core","log_hotels_core",TH,EN,VT,*CTRL],["country_analysis"]))
    return rows

def shapley_models(groups):
    rows, models = [],[]
    blocks = {"objective_biodiversity":[VT,TH,EN,SPEC],"geography_accessibility":GEO,
              "institutional_regime":["is_5a_or_whs","country_analysis","subregion_regime"],
              "commercial_infrastructure":[CABLE,"log_tourism_core","log_hotels_core",HFP]}
    variables = list(itertools.chain.from_iterable(blocks.values()))
    categories = ["subregion_regime","country_analysis"]
    for s in [GROUPS[i] for i in (0,2,3,6,10)]:
        sub = groups[s]
        models.extend(fit(sub,s,"M5_four_blocks",Y,[k for k in variables if k not in categories],categories))
        a = sub.dropna(subset=[Y,*variables])
        y = a[Y].to_numpy(); sst = ((y-y.mean())**2).sum()
        coalition = {frozenset():0.}
        for size in range(1,5):
            for subset in itertools.combinations(blocks,size):
                use = [k for b in subset for k in blocks[b]]
                _,x,*_ = design(a,[k for k in use if k not in categories],[k for k in categories if k in use])
                residual = y-x@np.linalg.lstsq(x,y,rcond=None)[0]
                coalition[frozenset(subset)] = 1-residual@residual/sst
        full = coalition[frozenset(blocks)]
        phi = {}
        for block in blocks:
            phi[block] = sum((coalition[h|{block}]-val)/(4*math.comb(3,len(h))) for h,val in coalition.items() if block not in h)
            rows.append(dict(sample=s,n_frame=len(sub),N=len(a),block=block,block_fields=" | ".join(blocks[block]),
                             shapley_r2=phi[block],share_explained_pct=100*phi[block]/full,full_r_squared=full,
                             standalone_r_squared=coalition[frozenset({block})],n_coalitions=len(coalition)))
        assert np.isclose(sum(phi.values()),full) and min(phi.values())>-1e-10
        assert np.isclose(models[-1]["r_squared"],full)
    return models,pd.DataFrame(rows)


def wilcoxon_exact(delta):
    # Two-sided sign-flip distribution of nonzero absolute-difference midranks.
    v = np.asarray(delta)
    v = v[v!=0]
    if not len(v):
        return 0.,1.
    ranks = np.rint(2*stats.rankdata(np.abs(v))).astype(int)
    observed = min(ranks[v>0].sum(),ranks[v<0].sum())
    step = np.gcd.reduce(ranks)
    cutoff = int(observed//step)
    ways = np.zeros(cutoff+1); ways[0] = 1
    for weight in ranks//step:
        if weight<=cutoff:
            ways[weight:] += ways[:-weight]
    return observed/2,min(1.,2*ways.sum()/float(2**len(v)))

def spillovers(d):
    rows = []
    pairs = {"human_footprint":(HFP,"hfp2024_gateway5km_mean"),
             "human_observations_per_km2":("core_gbif_human_obs_per_km2","gw5km_gbif_human_obs_per_km2"),
             "inat_per_km2":("core_gbif_inat_per_km2","gw5km_gbif_inat_per_km2"),
             "scenic_cableway_ways":("osm_core_scenic_cableway_ways","osm_gw5km_scenic_cableway_ways"),
             "aerialway_ways":("osm_core_aerialway_ways","osm_gw5km_aerialway_ways"),
             "aerialway_km":("osm_core_aerialway_km","osm_gw5km_aerialway_km"),
             "tourism_total":("osm_core_tourism_total","osm_gw5km_tourism_total"),
             "hotels_resorts":("osm_core_tourism_hotel_resort","osm_gw5km_tourism_hotel_resort")}
    assert np.allclose(d.hfp2024_edge_gradient.dropna(),(d.hfp2024_gateway5km_mean-d[HFP]).dropna())
    for label,sub in [("ALL_726",d),("China_ALL_427",d[d.region.eq("China")]),*d.groupby("subregion_regime")]:
        for metric,(core,gw) in pairs.items():
            a = sub[[core,gw]].dropna()
            if not len(a):
                continue
            x,y = a[core],a[gw]
            delta = y-x
            w,pv = wilcoxon_exact(delta)
            r = dict(effect="paired_summary",sample=label,metric=metric,n_frame=len(sub),N=len(a),
                     core_field=core,gateway_field=gw,core_mean=x.mean(),gateway_mean=y.mean(),
                     core_median=x.median(),gateway_median=y.median(),delta_mean=delta.mean(),delta_median=delta.median(),
                     fraction_gateway_gt_core=(delta>0).mean(),n_zero_difference=(delta==0).sum(),wilcoxon_w=w,
                     wilcoxon_p_exact=pv,core_positive_share=x.gt(0).mean(),gateway_positive_share=y.gt(0).mean())
            if metric.endswith("per_km2"):
                ratio = np.log((y+.01)/(x+.01))
                r.update(mean_log_density_ratio=ratio.mean(),median_log_density_ratio=ratio.median())
            rows.append(r)
    for outcome in ["hfp2024_edge_gradient",HFP]:
        rows.extend(fit(d,"ALL_726","gateway_regression_"+outcome,outcome,
                        [Y,"has_cableway_core","is_5a","is_whs",*GEO],["subregion_regime"]))
    return pd.DataFrame(rows)

def robustness(groups):
    rows = []
    for s in [GROUPS[i] for i in (0,1,3,2,10,6)]:
        frame = groups[s]
        def run(test,variant,sub,outcome=Y,bio=TH,extra=(),q=None,applicable=True):
            base = dict(sample=s,test=test,variant=variant,eligible_frame=len(frame),n_frame=len(sub),
                        frame_filter_removed=len(frame)-len(sub),outcome=outcome,quantile=q)
            if not applicable or not len(sub):
                status = "country_absent" if not applicable else "empty_after_country_exclusion"
                rows.extend(dict(base,term=k,focal=f,status=status,N=0) for k,f in [(bio,"biodiversity"),(CABLE,"cableway")])
                return
            res = fit(sub,s,f"R{test:02}_{variant}",outcome,[bio,CABLE,*CTRL,*extra],["country_analysis"],
                      kind="QuantReg" if q is not None else "OLS",quantile=q,spatial=False)
            for r in res:
                if r["term"] in (bio,CABLE):
                    rows.append(dict(r,**{k:v for k,v in base.items() if k not in r},
                                     focal="cableway" if r["term"]==CABLE else "biodiversity",status="estimated"))
        run(1,"post_covid",frame)
        for i,(v,name) in enumerate([("views_2019_zero","pre_covid"),("views_covid_zero","covid"),
                 ("views_1925_zero","full_seven_years"),("local_views_2325_zero","local_language"),
                 ("non_en_views_2325_zero","non_english"),("en_views_2325_zero","english"),
                 ("n_wiki_langs_zero","language_breadth")],2):
            run(i,name,frame,outcome="log_"+v)
        run(9,"exclude_landscape_entity",frame.loc[~frame.wiki_scope.eq("landscape_entity")])
        run(9,"confirmed_exact_articles_only",frame.loc[frame.wiki_scope.isin(["exact_pa_qid","exact_nnr"])])
        run(10,"attention_per_km2",frame,outcome="log_attention_density")
        for t in ("mammals","birds","amphibians"):
            run(11,"threatened_"+t,frame,bio="z_threatened_"+t)
        run(12,"museum_specimen_density",frame,bio=SPEC)
        run(13,"exact_gbif_polygons",frame.loc[frame.gbif_status.eq("ok")])
        for q in (.25,.5,.75):
            run(14,f"Q{int(q*100)}",frame,q=q)
        for c in ("China","United States","Canada","Italy"):
            which = frame.country_analysis.eq(c)
            run(15,"exclude_"+c.replace(" ","_"),frame.loc[~which],applicable=which.any())
        run(16,"adm2_only_plus_inception",frame.loc[frame.subnational_adm2_gdp_pc_ppp_2022_core.notna()],
            extra=["inception_year_clean"])
    out = pd.DataFrame(rows)
    baselines = out.loc[out.test.eq(1)].set_index(["sample","focal"]).estimate
    out["baseline_estimate"] = [baselines.loc[s,f] for s,f in zip(out["sample"],out.focal)]
    # Near-zero fitted quantile slopes lack directional information.
    eligible = out.status.eq("estimated") & out.estimate.notna()
    same = np.sign(out.estimate)==np.sign(out.baseline_estimate)
    out["same_sign_as_baseline"] = (same & out.estimate.abs().gt(1e-8)).astype("boolean").where(eligible)
    out["same_sign_and_spatial_p_lt_05"] = (out.same_sign_as_baseline & out.p_spatial_block.lt(.05)).where(out.p_spatial_block.notna())
    return out

def atlas(d):
    valid = d.loc[d.cadi_global.notna()].reset_index()
    cols = ["pa_id","name_en","name_local","country","country_analysis","subregion_regime",*BIO,
            "has_wiki","all_lang_views_2023_2025","views_2325_zero","has_cableway_core",
            "osm_core_tourism_total","z_bio_cons_std","z_log_views_2325","cadi_global"]
    halves = []
    for key,ascending,n in [("highest_deficit",False,35),("lowest_deficit",True,20)]:
        part = valid.sort_values(["cadi_global","pa_id"],ascending=[ascending,True]).head(n)[cols].copy()
        part.insert(0,"rank",np.arange(1,n+1)); part.insert(0,"tail",key)
        halves.append(part)
    out = pd.concat(halves,ignore_index=True)
    assert len(out)==out.pa_id.nunique()==55
    return out

def stability_counts(rob):
    counts = []
    for (s,f),g in rob.loc[rob.test.ne(1)&rob.status.eq("estimated")].groupby(["sample","focal"],sort=False):
        ps = g.same_sign_as_baseline
        both = g.same_sign_and_spatial_p_lt_05
        sign_groups = g.groupby("test").same_sign_as_baseline.all()
        counts.append(dict(sample=s,focal=f,estimated_variants=len(g),same_direction=int(ps.sum()),
                           spatial_inference_variants=int(both.count()),same_direction_spatial_p_lt_05=int(both.sum()),
                           evaluable_test_families=len(sign_groups),families_all_variants_same_direction=int(sign_groups.sum())))
    return pd.DataFrame(counts)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def csv_out(key,frame):
    assert not np.isinf(frame.select_dtypes("number").to_numpy(dtype=float,na_value=np.nan)).any(),key
    path = OUT/(FILES[key]+".csv")
    frame.to_csv(path,index=False,encoding="utf-8-sig")
    back = pd.read_csv(path,encoding="utf-8-sig",float_precision="round_trip",low_memory=False)
    assert back.shape==frame.shape and list(back.columns)==list(frame.columns),key
    for k in frame.select_dtypes("number"):
        np.testing.assert_allclose(back[k].to_numpy(dtype=float,na_value=np.nan),
                                   frame[k].to_numpy(dtype=float,na_value=np.nan),rtol=2e-15,atol=0,equal_nan=True)
    return path

def verify_acl(path):
    r = subprocess.run(["icacls.exe",str(path),"/verify"],capture_output=True,check=True)
    msg = (r.stdout+r.stderr).decode("mbcs",errors="replace").strip().splitlines()
    return dict(exit_code=r.returncode,diagnostic=msg[-1] if msg else "")

def clean(value):
    if isinstance(value,dict):
        return {str(k):clean(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):
        return [clean(v) for v in value]
    if isinstance(value,np.generic):
        return clean(value.item())
    if isinstance(value,float) and not np.isfinite(value):
        assert np.isnan(value)
        return None
    return None if value is pd.NA else value

def receipt(tables,counts,audit):
    def display(title,data,cols=None):
        print("\n"+title)
        print((data if cols is None else data[cols]).to_string(index=False,na_rep=".",float_format=lambda v:f"{v:.5g}"))
    print("\nSTEP 4 | Catalog IDs 726 | Linked 456 | Structural zeros 270 | GDP 726 | CADI 725")
    c = tables["corr"]; m = tables["models"]; s = tables["spill"]; r = tables["robust"]
    display("Dual truth | 2023-2025 attention",c[c["sample"].isin(GROUPS[:2])&c.metric.isin(
        ["core_gbif_human_obs","core_gbif_inat_per_km2","core_gbif_ebird",*BIO,"core_gbif_specimen_per_km2",CABLE])],
        ["sample","metric","N","spearman_rho","spearman_ci_low","spearman_ci_high","spearman_p_exact","partial_spearman_rho"])
    fields = ["sample","model","term","N","estimate","se_HC3","se_country","se_spatial_block",
              "p_spatial_block","moran_i_k8","moran_p_permutation"]
    display("Country-adjusted slopes, dual-truth horse race, infrastructure and trail/road models",
            m[(m.model.eq("M1b_"+TH)&m.term.eq(TH)) | (m.model.eq("M2_dual_truth")&m.term.isin([TH,EN,INAT])) |
              (m.model.eq("M5_four_blocks")&m.term.eq(CABLE))|
              (m.model.eq("M6_trail_road")&m.term.isin(["log_trail_km","log_road_km","trail_minus_road"]))],fields)
    display("Regime-specific pooled interaction slopes and Wald contrasts",
            m[m.model.isin(["M3_"+TH,"M3_"+CABLE]) & (m.term.str.contains("*",regex=False)|
              m.effect.eq("wald_slope_difference"))],["sample","model","term","N","slope_group_N","estimate","se_spatial_block","p_spatial_block"])
    display("China | hurdle models and all-China OLS",m[m.model.str.startswith("M4_") & m.term.isin(
        [TH,EN,"is_5a_or_whs","has_cableway_core","log_tourism_core"])],
        ["model","effect","term","N","estimate","se_spatial_block","p_spatial_block","moran_i_k8"])
    sh = tables["shapley"]
    display("Exact block Shapley contributions to R-squared",sh.pivot(index=["sample","N","full_r_squared"],
            columns="block",values="shapley_r2").reset_index())
    display("Paired external ring versus core | group means and fractions",s[s.effect.eq("paired_summary")&
            s.metric.isin(["human_footprint","human_observations_per_km2","inat_per_km2"])],
            ["sample","metric","N","core_mean","gateway_mean","delta_mean","mean_log_density_ratio","fraction_gateway_gt_core","wilcoxon_p_exact"])
    display("Adjusted human footprint and edge gradients",s[s.effect.eq("coefficient")&s.term.isin(
            [Y,"has_cableway_core","is_5a","is_whs"])],["outcome","term","N","estimate","se_spatial_block","p_spatial_block","moran_i_k8"])
    display("Baseline joint controlled slopes in each robustness frame",r[r.test.eq(1)],
            ["sample","term","N","estimate","se_spatial_block","p_spatial_block"])
    display("Sensitivity | agreement with baseline sign, excluding baseline",counts)
    display("Views | pairwise exact conditional rank tests",tables["pairs"].loc[lambda x:x.metric.eq("views_2325_zero")],
            ["group_a","group_b","n_a","n_b","cliffs_delta","mean_fold_a_over_b","p_mw_exact"])
    print("\nAudit |",len(ALLOWED) if PARQUET else len(ALLOWED)-1,"data files ACL verified.",
          "No raster or external-cache access. Final file hashes and full-precision records are in",JSON_NAME,flush=True)

def main():
    assert OUT.is_dir()
    hashes = {p.name:sha(p) for p in INPUTS}
    d,audit = panel()
    g = samples(d)
    paths = [csv_out("panel",d.reset_index())]
    if PARQUET:
        parq = OUT/(FILES["panel"]+".parquet")
        d.reset_index().to_parquet(parq,index=False,engine=PARQUET)
        pd.testing.assert_frame_equal(pd.read_parquet(parq,engine=PARQUET),d.reset_index(),check_dtype=False)
        paths.append(parq)
    tables = {}
    def save(key,frame):
        tables[key] = frame
        paths.append(csv_out(key,frame))
        print(f"{FILES[key]} | {len(frame)} rows",flush=True)
    save("desc",descriptives(d,g))
    save("pairs",pairwise(d))
    save("corr",corr_table(g))
    m = main_models(g)
    m5,sh = shapley_models(g)
    save("models",pd.DataFrame(m+m5))
    save("shapley",sh)
    save("spill",spillovers(d))
    save("robust",robustness(g))
    save("atlas",atlas(d))
    assert set(tables["robust"].test)==set(range(1,17))
    assert len(tables["corr"])==19*11 and len(tables["shapley"])==4*5
    valid = tables["corr"].status.eq("ok")
    assert tables["corr"].loc[valid,"spearman_p_exact"].between(0,1).all()
    assert set(tables["models"].model.str.split("_").str[0]) >= {"M1a","M1b","M1c","M2","M3","M4","M5","M6"}
    assert hashes=={p.name:sha(p) for p in INPUTS}
    pcheck = pd.read_csv(paths[0],float_precision="round_trip")
    assert len(pcheck)==pcheck.pa_id.nunique()==726 and pcheck.pa_id.tolist()==d.index.tolist()
    assert not pcheck.filter(regex="_gbif_").select_dtypes("number").eq(-1).any().any()
    counts = stability_counts(tables["robust"])
    audit.update(input_sha256=hashes,script_sha256=sha(Path(__file__)),rows=len(d),
                 n_wiki=int(d.has_wiki.sum()),n_structural_zero=int((~d.has_wiki).sum()),
                 n_adm2_only=int(d.subnational_adm2_gdp_pc_ppp_2022_core.count()),
                 n_gdp=int(d.gdp_pc_ppp_harmonized.count()),n_cadi=int(d.cadi_global.count()),
                 n_inception=int(d.inception_year_clean.count()),groups={k:len(v) for k,v in g.items()},
                 output_sha256={p.name:sha(p) for p in paths})
    audit["acl_verify"] = {p.name:verify_acl(p) for p in paths}
    audit["external_cache"] = {"aux_xml_files_created_by_analysis":0,"scope":"process only",
                               "basis":"Six local CSV inputs. No raster I/O. PAM disabled. Direct final output allowlist. External cache was never traversed."}
    methods = dict(
        units="One row per catalog pa_id. Coincident centroids and repeated OSM relations are retained. n_frame denotes eligible IDs and N denotes observed cases.",
        attention="Only unlinked PAs receive structural zero. Raw multilingual fields retain missing values. Linked source zeroes are retained, including on the intensive margin.",
        gdp="Harmonized log GDP uses national 2023 PPP only when 2022 core ADM2 PPP is missing. Strict test 16 also requires observed inception.",
        gbif="Negative counts are missing. Ring densities require valid core, outer and ring counts and exact outer minus core equality. Nonnegative reported counts remain visible with validity flags.",
        cadi="Population SD (ddof=0). Each component and the threatened/endemic average are standardized within the stated universe. Views include all IDs in that universe. Ties in atlas cutoffs break by pa_id.",
        ranks="Unadjusted Spearman uses midranks. Pearson uses log1p of both nonnegative fields. Paired PA percentile bootstrap reranks each draw. Valid replicate counts exclude constant draws.",
        exact_correlation_tests="Binary: full conditional rank-sum distribution and doubled smaller inclusive tail. Other predictors: exact absolute-Spearman test conditional on synchronized paired swaps, counting every one of up to 2^32 transformations by meet-in-the-middle. Pair low/high attention ranks, stable catalog tie order, assign pairs round-robin to 32 groups. The unrestricted absolute-tail permutation comparison uses 9,999 random draws with plus-one correction and a binomial interval. The asymptotic p-value is also separate.",
        partial="Rank all six complete-case variables. Regress both focal ranks on ranked controls and intercept. Partial p uses a t approximation. Undefined if ranks are explained by controls (including travel time itself). Bootstrap repeats the full residualization.",
        pairwise="Conditional exact Mann-Whitney U label distribution includes ties. Welch p uses Satterthwaite df. A/B mean and median ratios require a positive denominator and meaningful ratio scale. Cliff delta is positive when A tends to be larger.",
        regression="OLS reports R2 and adjusted R2. Logit reports McFadden pseudo-R2. QuantReg reports check-loss pseudo-R2. Numerical standardization is reversed for all regression coefficients and covariance estimates. Country FE uses the modal complete-case country as reference. All complete-case sample hashes use catalog order.",
        contrasts="M3 fits all group slopes directly with regime and country intercept controls. One-df Wald statistics test China minus each comparator in the same model. Covariance-specific p uses the stated reference df.",
        covariance="OLS HC3 uses residual/(1-h). Logit HC3 uses score/(1-h) and weighted leverage. CR1 cluster sandwiches use G/(G-1)*(n-1)/(n-p) and t(G-1). Country inference requires at least three countries. HC3 on singleton-dependent contrasts is undefined. OLS HC3 uses t(n-p), logit HC3 uses normal. AMEs use the delta method, discrete changes for binary predictors.",
        quantiles="Statsmodels quantile fit is checked against an LP optimum; refinements are labeled. Sparsity-scaled score sandwich, HC3-type leverage adjustment and CR1 inference. Smooth-density SEs withheld at a fitted atom or undefined density.",
        moran="Residuals centered in the estimation sample. Eight nearest spherical centroid neighbors, inverse great-circle distance, row standardized. Coincident distances floored at 1 metre. Stable catalog order breaks distance ties. Two-sided permutation diagnostic about -1/(N-1), 999 draws, plus-one p.",
        shapley="Exact four-block Shapley values average all 24 block orders using 16 subset fits on the same complete cases within each sample. Shares are percentages of full-model R2. Block allocation is descriptive.",
        spillover="Paired samples throughout. Positive delta is gateway minus core. Exact signed-rank sign-flip distribution drops zero differences, includes tied midranks. Log GBIF ratio uses 0.01 records/km2 in both numerator and denominator. Gateway tourism is available only in China.",
        robustness="Joint threatened richness and cableway slopes with geographic controls, core footprint and country FE. Alternate biodiversity predictors replace threatened richness. Test 9 reports landscape-alias exclusion and documented exact article scopes (exact_pa_qid, exact_nnr). Inapplicable country deletions are recorded. Baseline excluded from sensitivity counts. Same sign requires absolute slope above 1e-8; spatial significance also requires p<0.05. Family success requires every estimable variant to agree in sign. Direction agreement does not establish statistical significance.",
        software=dict(python=sys.version.split()[0],numpy=np.__version__,pandas=pd.__version__,scipy=scipy.__version__,
                      statsmodels=statsmodels.__version__,parquet=PARQUET),seed=SEED,bootstrap_draws=BOOT)
    result = dict(audit=audit,methods=methods,robustness_counts=counts.to_dict("records"),
                  tables={FILES[k]:v.to_dict("records") for k,v in tables.items()})
    target = OUT/JSON_NAME
    # Verify the final JSON path's inherited ACL and store the receipt at that same path.
    with target.open("w",encoding="utf-8") as f:
        audit["acl_verify"][target.name] = verify_acl(target)
        json.dump(clean(result),f,ensure_ascii=False,allow_nan=False,indent=2)
        f.write("\n")
    verify_acl(target)
    with target.open(encoding="utf-8") as f:
        stored = json.load(f)
    for k,v in tables.items():
        assert len(stored["tables"][FILES[k]])==len(v)
    assert stored["audit"]["rows"]==726 and set(stored["audit"]["acl_verify"])=={p.name for p in [*paths,target]}
    receipt(tables,counts,audit)

if __name__=="__main__":
    with threadpool_limits(limits=1):
        main()

