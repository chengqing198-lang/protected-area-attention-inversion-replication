"""Step 3a. Native-grid, pixel-weighted PA statistics from the local input cache.

Run with python -B.
The 2015 GDP field is in constant 2011 international dollars. Its geographic
extent comes from the actual coordinate axes. A missing cell is never extrapolated
more than 25 km from the PA. Richness subset names ending in 'endemic' refer to
the source's below-median range-size group. Composite maxima sum the taxon maxima.
"""
import os
import sys
from pathlib import Path

os.environ["GDAL_PAM_ENABLED"] = "NO"
os.environ["PROJ_NETWORK"] = "OFF"
os.environ["GDAL_DISABLE_READDIR_ON_OPEN"] = "EMPTY_DIR"
sys.dont_write_bytecode = True
ENV = Path('./env')
if Path(sys.executable).resolve() != (ENV / "python.exe").resolve():
    raise RuntimeError(f"Run with {ENV / 'python.exe'}")
BIN = ENV / "Library" / "bin"
os.environ["PATH"] = str(BIN) + os.pathsep + os.environ["PATH"]
_dll_directory = os.add_dll_directory(str(BIN))
os.environ["PROJ_DATA"] = str(ENV / "Library" / "share" / "proj")
os.environ["GDAL_DATA"] = str(ENV / "Library" / "share" / "gdal")

import ctypes
import hashlib
import math
from collections import Counter
from contextlib import contextmanager

import numpy as np
import pandas as pd
import shapely
from osgeo import gdal, ogr, osr
from pyproj import CRS, Transformer
from shapely import affinity
from shapely.geometry import box

gdal.UseExceptions()
ogr.UseExceptions()
gdal.SetCacheMax(384 * 1024 * 1024)

PROJECT = Path(__file__).resolve().parents[1]
CACHE = Path(os.environ.get("EXTERNAL_DATA_CACHE", "./external_cache"))
RASTERS = CACHE / "rasters"
GPKG = CACHE / "polygons" / "master_cross_continental_pas_v1.gpkg"
OUTPUT = PROJECT / "02_raw_public_metrics" / "pa_objective_biodiversity_and_covariates_726.csv"
BIO_DIR = RASTERS / "biodiversity_mapping" / "BiodiversityMapping_TIFFs_2019_03d14"
BIO = {
    "mammals_all": "Mammals/Richness_10km_MAMMALS_mar2018_EckertIV.tif",
    "mammals_threatened": "Mammals/Richness_10km_MAMMALS_mar2018_EckertIV_threatened.tif",
    "mammals_endemic": "Mammals/Richness_10km_MAMMALS_mar2018_EckertIV_less_than_median.tif",
    "birds_all": "Birds/Richness_10km_Birds_v7_EckertIV_no_seabirds.tif",
    "birds_threatened": "Birds/Richness_10km_Birds_v7_EckertIV_threatened_no_seabirds.tif",
    "birds_endemic": "Birds/Richness_10km_Birds_v7_EckertIV_less_than_median_no_seabirds2.tif",
    "amphibians_all": "Amphibians/Richness_10km_AMPHIBIANS_dec2017_EckertIV.tif",
    "amphibians_threatened": "Amphibians/Richness_10km_AMPHIBIANS_dec2017_EckertIV_threatened.tif",
    "amphibians_endemic": "Amphibians/Richness_10km_AMPHIBIANS_dec2017_EckertIV_less_than_median.tif",
}
N_PA = 726
GDP_FIELD = "gdp_per_capita_ppp_2015_core_mean"
MISSING = float("nan")


def sidecar_inventory():
    """Track all cache-side PAM files, including their contents and modification times."""
    return {p: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).digest())
            for p in CACHE.rglob("*.aux.xml")}


def read_master():
    attrs, layers = {}, {}
    with gdal.OpenEx(str(GPKG), gdal.OF_VECTOR | gdal.OF_READONLY,
                     open_options=["IMMUTABLE=YES"]) as ds:
        for layer_name in ("core_polygons", "gateway_5km_rings"):
            layer = ds.GetLayerByName(layer_name)
            if layer.GetSpatialRef().GetAuthorityCode(None) != "4326":
                raise ValueError(f"Unexpected CRS in {layer_name}")
            geoms = {}
            for feature in layer:
                key = feature["pa_id"]
                if not key or key in geoms:
                    raise ValueError(f"Missing or duplicate PA key {key!r} in {layer_name}")
                geom = shapely.from_wkb(bytes(feature.GetGeometryRef().ExportToIsoWkb()))
                if geom.is_empty:
                    raise ValueError(f"Empty geometry in {layer_name} for {key}")
                geoms[key] = shapely.force_2d(geom)
                if layer_name == "core_polygons":
                    attrs[key] = dict(feature.items())
            layers[layer_name] = geoms
    cores, rings = layers.values()
    if len(cores) != N_PA or cores.keys() != rings.keys():
        raise ValueError("Core/ring ID sets or master count differ")

    def pacific(geom):
        shifted = shapely.transform(geom, lambda xy: np.column_stack((xy[:, 0] % 360, xy[:, 1])))
        return shapely.union_all(list(shifted.geoms))

    def seam_parts(geom):
        east = geom.intersection(box(0, -90, 180, 90))
        west = affinity.translate(geom.intersection(box(180, -90, 360, 90)), xoff=-360)
        return [part for part in (east, west) if part.area > 0]

    for key, core in cores.items():
        ring = rings[key]
        if core.bounds[2] - core.bounds[0] > 180 or ring.bounds[2] - ring.bounds[0] > 180:
            # Join the supplied pieces across the Pacific seam. Some exterior
            # ring pieces overlap the opposite core piece after longitude wrap.
            # Subtract that overlap so gateway samples remain external.
            joined_core = pacific(core)
            cores[key] = seam_parts(joined_core)
            rings[key] = seam_parts(pacific(ring).difference(joined_core))
            print(f"Antimeridian core and external ring normalized in memory: {key}", flush=True)
        else:
            if not (core.is_valid and ring.is_valid):
                raise ValueError(f"Invalid input geometry for {key}")
            cores[key], rings[key] = [core], [ring]
    return pd.DataFrame(attrs.values()).set_index("pa_id"), cores, rings


def projected(zones, spatial_ref):
    target = CRS.from_wkt(spatial_ref.ExportToWkt())
    if target.equals(CRS.from_epsg(4326), ignore_axis_order=True):
        return zones
    transform = Transformer.from_crs(4326, target, always_xy=True).transform
    return {key: [shapely.transform(g, transform, interleaved=False) for g in parts]
            for key, parts in zones.items()}


def window(ds, bounds):
    x, dx, rx, y, ry, dy = ds.GetGeoTransform()
    if rx != 0 or ry != 0 or dx <= 0 or dy >= 0:
        raise ValueError("Expected a north-up native grid")
    left, bottom, right, top = bounds
    col = max(0, math.floor((left - x) / dx))
    row = max(0, math.floor((top - y) / dy))
    end_col = min(ds.RasterXSize, math.ceil((right - x) / dx))
    end_row = min(ds.RasterYSize, math.ceil((bottom - y) / dy))
    if col < end_col and row < end_row:
        return col, row, end_col - col, end_row - row


def polygon_mask(ds, geom, win, touched):
    col, row, width, height = win
    x, dx, _, y, _, dy = ds.GetGeoTransform()
    ref = ds.GetSpatialRef()
    with gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte) as mask:
        mask.SetSpatialRef(ref)
        mask.SetGeoTransform((x + col * dx, dx, 0, y + row * dy, 0, dy))
        with ogr.GetDriverByName("MEM").CreateDataSource("") as vector:
            layer = vector.CreateLayer("zone", ref, ogr.wkbUnknown)
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometry(ogr.CreateGeometryFromWkb(geom.wkb))
            layer.CreateFeature(feature)
            opts = ["ALL_TOUCHED=TRUE"] if touched else []
            gdal.RasterizeLayer(mask, [1], layer, burn_values=[1], options=opts)
            return mask.ReadAsArray().astype(bool)


def select_pixels(ds, parts, read, allow_centroid=False):
    """Return a bands-by-cells array. Use one selection rule for all pieces of a PA."""
    blocks = []
    for geom in parts:
        win = window(ds, geom.bounds)
        if win:
            values, valid = read(win)
            if np.any(valid):
                blocks.append((geom, win, values, valid))
    for touched, method in [(False, "center"), (True, "all_touched")]:
        selected = []
        for geom, win, values, valid in blocks:
            keep = valid & polygon_mask(ds, geom, win, touched)
            if keep.any():
                selected.append(values[:, keep])
        if selected:
            return np.concatenate(selected, axis=1), method
    if allow_centroid:
        # Multiple seam pieces are processed separately above. A centroid in
        # their native planar gap could sample a different continent.
        if len(parts) == 1:
            p = parts[0].centroid
            x, dx, _, y, _, dy = ds.GetGeoTransform()
            c, r = math.floor((p.x - x) / dx), math.floor((p.y - y) / dy)
            if 0 <= c < ds.RasterXSize and 0 <= r < ds.RasterYSize:
                values, valid = read((c, r, 1, 1))
                if valid[0, 0]:
                    return values[:, valid], "centroid"
    return None, "no_valid_cell"


def single_band_reader(ds, kind):
    band = ds.GetRasterBand(1)
    nodata = band.GetNoDataValue()
    flags = band.GetMaskFlags()
    def read(win):
        a = band.ReadAsArray(*win)
        valid = np.isfinite(a)
        if nodata is not None:
            valid &= a != nodata
        if flags not in (gdal.GMF_ALL_VALID, gdal.GMF_NODATA):
            valid &= band.GetMaskBand().ReadAsArray(*win) != 0
        if kind == "travel":
            valid &= (a >= 0) & (a != 65535)  # UInt16 file declares -1; stored water is 65535.
        if kind == "hfp" and np.any(valid & ((a < 0) | (a > 50))):
            raise ValueError("HFP outside verified global 0..50 range")
        return a[None, :, :], valid
    return read


def environmental(frame, cores, rings):
    datasets = [
        ("hfp", RASTERS / "hfp2024" / "hfp2024.tif"),
        ("travel", RASTERS / "travel_time_to_cities_11.tif"),
        ("elev", RASTERS / "worldclim_elev" / "wc2.1_2.5m_elev.tif"),
    ]
    for kind, path in datasets:
        with gdal.Open(str(path), gdal.GA_ReadOnly) as ds:
            read = single_band_reader(ds, kind)
            for zone, geoms in [("core", cores), ("gateway5km", rings)]:
                if kind == "elev" and zone != "core":
                    continue
                rows = []
                for key, parts in projected(geoms, ds.GetSpatialRef()).items():
                    values, method = select_pixels(ds, parts, read)
                    a = values[0] if values is not None else np.empty(0)
                    mean = float(a.mean(dtype=np.float64)) if a.size else MISSING
                    prefix = {"hfp": "hfp2024", "travel": "travel_time_50k", "elev": "elev"}[kind]
                    prefix += "_" + zone
                    row = {"pa_id": key, prefix + "_method": method, prefix + "_n_cells": a.size}
                    if kind == "hfp":
                        row[prefix + "_mean"] = mean
                        if zone == "core":
                            row[prefix + "_p90"] = np.percentile(a, 90) if a.size else MISSING
                            row[prefix + "_intact_share"] = (a < 4.0).mean() if a.size else MISSING
                    elif kind == "travel":
                        row[prefix + "_mean_min"] = mean
                        if zone == "core":
                            row[prefix + "_min_min"] = a.min() if a.size else MISSING
                    else:
                        row.update(elev_core_mean_m=mean,
                                   elev_core_max_m=a.max() if a.size else MISSING,
                                   elev_core_sd_m=a.std(dtype=np.float64, ddof=0) if a.size else MISSING,
                                   elev_core_range_m=float(a.max()) - float(a.min()) if a.size else MISSING)
                    rows.append(row)
                stats = pd.DataFrame(rows).set_index("pa_id")
                frame = frame.join(stats, validate="one_to_one")
                print(prefix, dict(stats[prefix + "_method"].value_counts()), flush=True)
    frame["hfp2024_edge_gradient"] = frame.hfp2024_gateway5km_mean - frame.hfp2024_core_mean
    return frame



@contextmanager
def open_netcdf(path):
    """Read NetCDF4 with the installed local C library from the specified Python.
    The Python environment's GDAL has no NetCDF driver or Python NetCDF4 binding.
    """
    candidates = [BIN / "netcdf.dll", ENV.parent.parent / "Library" / "bin" / "netcdf.dll"]
    dll = next(p for p in candidates if p.is_file())
    lib = ctypes.CDLL(str(dll), winmode=0x1100)  # Include the DLL's own dependency directory.
    lib.nc_strerror.restype = ctypes.c_char_p
    def check(status):
        if status != 0:
            raise RuntimeError(lib.nc_strerror(status).decode(errors="replace"))
    handle = ctypes.c_int()
    check(lib.nc_open(os.fsencode(path), 0, ctypes.byref(handle)))  # NC_NOWRITE
    try:
        yield lib, handle, check
    finally:
        check(lib.nc_close(handle))


def load_gdp():
    path = RASTERS / "GDP_per_capita_PPP_1990_2015_v2.nc"
    with open_netcdf(path) as (lib, handle, check):
        def get_id(name, lookup):
            ident = ctypes.c_int()
            check(lookup(handle, name.encode(), ctypes.byref(ident)))
            return ident.value

        dims, coords = [], []
        for name in ("time", "latitude", "longitude"):
            dim = get_id(name, lib.nc_inq_dimid)
            var = get_id(name, lib.nc_inq_varid)
            size = ctypes.c_size_t()
            check(lib.nc_inq_dimlen(handle, dim, ctypes.byref(size)))
            axis = np.empty(size.value, np.float64)
            check(lib.nc_get_var_double(handle, var, ctypes.c_void_p(axis.ctypes.data)))
            dims.append(dim)
            coords.append(axis)
        time, lat, lon = coords
        gdp = get_id("GDP_per_capita_PPP", lib.nc_inq_varid)
        nd = ctypes.c_int()
        check(lib.nc_inq_varndims(handle, gdp, ctypes.byref(nd)))
        ids = (ctypes.c_int * nd.value)()
        check(lib.nc_inq_vardimid(handle, gdp, ids))
        year = np.flatnonzero(time == 2015)
        if list(ids) != dims or year.size != 1 or time.max() != 2015:
            raise ValueError("Unexpected GDP dimensions or years")
        fill = ctypes.c_double()
        check(lib.nc_get_att_double(handle, gdp, b"_FillValue", ctypes.byref(fill)))
        data = np.empty((len(lat), len(lon)), np.float32)
        triple = ctypes.c_size_t * 3
        check(lib.nc_get_vara_float(handle, gdp, triple(int(year[0]), 0, 0),
                                    triple(1, *data.shape), ctypes.c_void_p(data.ctypes.data)))
        data[data == fill.value] = np.nan

    # Fit the step to all centers; tolerate the source coordinate rounding.
    dx = (lon[-1] - lon[0]) / (len(lon) - 1)
    dy = (lat[-1] - lat[0]) / (len(lat) - 1)
    if not (np.allclose(lon, lon[0] + dx * np.arange(len(lon)), rtol=0, atol=3e-5)
            and np.allclose(lat, lat[0] + dy * np.arange(len(lat)), rtol=0, atol=3e-5)
            and dx > 0 and dy < 0):
        raise ValueError("GDP axes are not regular west-east / north-south coordinates")
    if not np.isfinite(data).any() or np.nanmin(data) < 0:
        raise ValueError("Invalid GDP slice")
    ref = osr.SpatialReference()
    ref.ImportFromEPSG(4326)
    ref.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ds = gdal.GetDriverByName("MEM").Create("", len(lon), len(lat), 1, gdal.GDT_Float32)
    ds.SetSpatialRef(ref)
    ds.SetGeoTransform((lon[0] - dx / 2, dx, 0, lat[0] - dy / 2, 0, dy))
    ds.GetRasterBand(1).SetNoDataValue(np.nan)
    ds.GetRasterBand(1).WriteArray(data)
    print(f"GDP 2015: {len(lon)} x {len(lat)}, center coordinates "
          f"{lon[0]:.4f}..{lon[-1]:.4f} E, {lat[-1]:.4f}..{lat[0]:.4f} N; "
          f"{np.isfinite(data).sum()} valid cells", flush=True)
    return ds, data, lon, lat


def nearest_gdp(parts, data, lon, lat):
    """Distance from a land cell center to the nearest point of the PA in metres.
    Pixel-centered WGS84 azimuthal equidistant projections preserve radial
    ellipsoidal distances. Densify the supplied lon/lat edges before projection.
    """
    limit = 25_000
    best, value, near_extent = math.inf, MISSING, False
    for geom in parts:
        west, south, east, north = geom.bounds
        dlat = limit / 110_000
        maxlat = min(89.99, max(abs(north), abs(south)) + dlat)
        dlon = dlat / math.cos(math.radians(maxlat))
        cols = np.flatnonzero((lon >= west - dlon) & (lon <= east + dlon))
        rows = np.flatnonzero((lat >= south - dlat) & (lat <= north + dlat))
        if not (rows.size and cols.size):
            continue
        near_extent = True
        edges = shapely.segmentize(geom, 0.02)
        valid_r, valid_c = np.nonzero(np.isfinite(data[np.ix_(rows, cols)]))
        for r, c in zip(rows[valid_r], cols[valid_c]):
            x, y = lon[c], lat[r]
            crs = CRS.from_proj4(f"+proj=aeqd +lat_0={y} +lon_0={x} +ellps=WGS84 +units=m")
            transform = Transformer.from_crs(4326, crs, always_xy=True).transform
            local = shapely.transform(edges, transform, interleaved=False)
            distance = local.distance(shapely.Point(0, 0))
            if distance <= limit and distance < best:
                best, value = distance, float(data[r, c])
    if math.isfinite(best):
        return value, "nearest_land_25km", best / 1000
    return MISSING, "no_land_within_25km" if near_extent else "outside_extent_25km", MISSING


def economic(frame, cores):
    ds, data, lon, lat = load_gdp()
    rows = []
    with ds:
        read = single_band_reader(ds, "gdp")
        for key, parts in cores.items():
            values, method = select_pixels(ds, parts, read)
            distance = MISSING
            if values is None:
                value, method, distance = nearest_gdp(parts, data, lon, lat)
                count = int(np.isfinite(value))
            else:
                value, count = values[0].mean(dtype=np.float64), values.shape[1]
            rows.append((key, value, method, count, distance))
    stats = pd.DataFrame(rows, columns=["pa_id", GDP_FIELD, "gdp_2015_core_method",
                                        "gdp_2015_core_n_cells", "gdp_2015_nearest_land_km"])
    print("GDP methods", dict(stats.gdp_2015_core_method.value_counts()), flush=True)
    return frame.join(stats.set_index("pa_id"), validate="one_to_one")



def biodiversity(frame, cores):
    """Use a common 10 km analysis footprint defined by any mapped all-taxon count.
    The nine maps tally range polygons and store counts starting at 1. Within
    this footprint the absence of a range contributes zero *mapped* species.
    Outside the footprint leave every taxon missing. The per-layer positive-cell
    counts document the contribution of observed positive values to each mean.
    """
    names = list(BIO)
    paths = [str(BIO_DIR / p) for p in BIO.values()]
    with gdal.Open(paths[0]) as first:
        reference = first.GetSpatialRef()
        x0, dx, _, y0, _, dy = first.GetGeoTransform()
    nodata = []
    for path in paths:
        with gdal.Open(path) as ds:
            x, px, rx, y, ry, py = ds.GetGeoTransform()
            offsets = np.array([(x - x0) / dx, (y - y0) / dy])
            if not (reference.IsSame(ds.GetSpatialRef()) and px == dx and py == dy
                    and rx == 0 and ry == 0 and np.allclose(offsets, np.rint(offsets), atol=1e-8, rtol=0)):
                raise ValueError(f"Mismatched richness grid: {path}")
            nodata.append(ds.GetRasterBand(1).GetNoDataValue())
    missing = np.array(nodata)[:, None, None]
    totals = [i for i, name in enumerate(names) if name.endswith("_all")]
    # A memory-only VRT aligns different native raster extents by integer offsets.
    # Source data types and each band's fill are preserved without interpolation.
    with gdal.BuildVRT("", paths, separate=True, resampleAlg="nearest") as ds:
        if ds.RasterCount != len(names) or [ds.GetRasterBand(i + 1).GetNoDataValue()
                                            for i in range(len(names))] != nodata:
            raise ValueError("Richness stack differs from native band definitions")
        def read(win):
            data = ds.ReadAsArray(*win)
            present = (data != missing) & np.isfinite(data)
            if np.any(present & (data < 1)):
                raise ValueError("Expected positive source range counts")
            support = present[totals].any(axis=0)
            return np.where(present, data, 0), support

        rows = []
        for key, parts in projected(cores, reference).items():
            values, method = select_pixels(ds, parts, read, allow_centroid=True)
            count = values.shape[1] if values is not None else 0
            row = {"pa_id": key, "iucn_core_method": method, "iucn_core_n_cells": count}
            for i, name in enumerate(names):
                prefix = "iucn_" + name
                row[prefix + "_mean"] = values[i].mean(dtype=np.float64) if count else MISSING
                row[prefix + "_max"] = values[i].max() if count else MISSING
                row[prefix + "_positive_cells"] = np.count_nonzero(values[i]) if count else 0
            rows.append(row)
    stats = pd.DataFrame(rows).set_index("pa_id")
    for label, subset, stat in [("vertebrates", "all", "mean"), ("vertebrates", "all", "max"),
                                ("threatened", "threatened", "mean"), ("endemic", "endemic", "mean")]:
        members = [f"iucn_{taxon}_{subset}_{stat}" for taxon in ("mammals", "birds", "amphibians")]
        stats[f"iucn_{label}_{stat}"] = stats[members].sum(axis=1, min_count=3)
    print("Richness footprint", dict(stats.iucn_core_method.value_counts()), flush=True)
    return frame.join(stats, validate="one_to_one")


def metric_columns():
    taxon = [f"iucn_{name}_{stat}" for name in BIO for stat in ("mean", "max")]
    return taxon + [
        "iucn_vertebrates_mean", "iucn_vertebrates_max", "iucn_threatened_mean", "iucn_endemic_mean",
        "hfp2024_core_mean", "hfp2024_core_p90", "hfp2024_core_intact_share",
        "hfp2024_gateway5km_mean", "hfp2024_edge_gradient", "travel_time_50k_core_mean_min",
        "travel_time_50k_core_min_min", "travel_time_50k_gateway5km_mean_min",
        "elev_core_mean_m", "elev_core_max_m", "elev_core_sd_m", "elev_core_range_m", GDP_FIELD,
    ]


def validate(frame):
    if len(frame) != N_PA or not frame.index.is_unique or frame.index.hasnans:
        raise ValueError("Output must have 726 distinct PA identifiers")
    metrics = metric_columns()
    if np.isinf(frame[metrics].to_numpy(dtype=float)).any():
        raise ValueError("Infinite output value")
    for name in BIO:
        mean = frame[f"iucn_{name}_mean"]
        maximum = frame[f"iucn_{name}_max"]
        positive = frame[f"iucn_{name}_positive_cells"]
        if (mean < 0).any() or (mean > maximum).any() or (positive > frame.iucn_core_n_cells).any():
            raise ValueError(f"Invalid mapped counts for {name}")
    for col, lo, hi in [
        ("hfp2024_core_mean", 0, 50), ("hfp2024_gateway5km_mean", 0, 50),
        ("hfp2024_core_p90", 0, 50), ("hfp2024_core_intact_share", 0, 1),
        ("hfp2024_edge_gradient", -50, 50), ("elev_core_mean_m", -500, 9000),
        ("elev_core_max_m", -500, 9000), ("elev_core_range_m", 0, 9500),
        ("elev_core_sd_m", 0, 4750), (GDP_FIELD, 0, math.inf),
        ("gdp_2015_nearest_land_km", 0, 25),
    ]:
        if not frame[col].dropna().between(lo, hi).all():
            raise ValueError(f"Invalid physical range for {col}")
    cols = [c for c in metrics if c.startswith("travel_")]
    if (frame[cols] < 0).any().any() or (frame[cols] >= 65535).any().any():
        raise ValueError("Invalid travel time")
    if (frame.travel_time_50k_core_min_min > frame.travel_time_50k_core_mean_min).any():
        raise ValueError("Travel minimum exceeds mean")
    if (frame.elev_core_mean_m > frame.elev_core_max_m).any():
        raise ValueError("Elevation mean exceeds maximum")


def receipt(frame):
    metrics = metric_columns()
    counts = frame[metrics].count()
    print("Non-null extraction counts by number of metrics:", dict(Counter(counts)))
    print("Below 98% coverage:", counts[counts / len(frame) <= 0.98].to_dict())
    print("Complete PA records across all metrics:", frame[metrics].notna().all(axis=1).sum())
    region = frame.groupby("region").agg(
        PAs=("region", "size"), vertebrates=("iucn_vertebrates_mean", "mean"),
        core_HFP=("hfp2024_core_mean", "mean"), edge_gradient=("hfp2024_edge_gradient", "mean"),
        travel_min=("travel_time_50k_core_mean_min", "mean"), elev_m=("elev_core_mean_m", "mean"),
        GDP_2015_n=(GDP_FIELD, "count"))
    print(region.round(2).to_string())


def main():
    before = sidecar_inventory()
    try:
        frame, cores, rings = read_master()
        attrs = list(frame)
        frame = biodiversity(frame, cores)
        frame = environmental(frame, cores, rings)
        frame = economic(frame, cores)
        validate(frame)
        main_cols = attrs + metric_columns()
        frame = frame[main_cols + [c for c in frame if c not in main_cols]]
        # Write to the final file directly so Windows inherits its directory ACL.
        with OUTPUT.open("w", encoding="utf-8-sig", newline="") as output:
            frame.to_csv(output, lineterminator="\n")
        saved = pd.read_csv(OUTPUT, encoding="utf-8-sig", index_col="pa_id", float_precision="round_trip")
        pd.testing.assert_index_equal(frame.index, saved.index)
        pd.testing.assert_frame_equal(frame[metric_columns()], saved[metric_columns()], check_exact=True,
                                      check_dtype=False)
        receipt(saved)
    finally:
        after = sidecar_inventory()
        if before != after:
            raise RuntimeError("Cache PAM inventory changed during extraction")
        print(f"Cache PAM audit: {len(before)} before and after, zero additions or changes.", flush=True)


if __name__ == "__main__":
    main()

