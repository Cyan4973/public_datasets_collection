"""Pinned configuration of the IDEAM Santa Elena (9100SAN) EEC EDGE CfRadial
2.0-degree PPI sweep files collected by aws_ideam_santa_elena_eec_cfradial_rhohv_ccorh_i16,
and the checks shared by discover/download/build.

A file matches when its own netCDF classic header and the metadata variables
that precede the first [time, range] moment (bytes 0 .. meta_len-1) satisfy
every pin below. RHOHV and CCORH offsets are read from each file's header,
never hardcoded.
"""
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdf_header as cdf  # noqa: E402

FILE_SIZE = 49_358_028
N_TIME = 1351
N_RANGE = 960
META_MAX = 81_920          # prefix bytes probed by discovery
SERIES = {
    # source variable -> (series id, scale_factor (float32), units, valid code range for non-fill)
    "RHOHV": ("santa_elena_ppi2deg_rhohv_i16", 1e-4, "1", (0, 10000)),
    "CCORH": ("santa_elena_ppi2deg_ccorh_i16", 0.01, "dB", (0, 32767)),
}
FILL = -32768
F32 = lambda x: struct.unpack(">f", struct.pack(">f", x))[0]  # noqa: E731
PRT = F32(1.0 / 900.0)
PULSE_WIDTH = F32(8e-7)
N_SAMPLES = 40


def _text(b):
    return b.split(b"\x00", 1)[0].decode("latin1").strip()


def check_prefix(buf, file_size=None, key=None):
    """Validate the header + metadata prefix of one file. Returns a dict with
    the per-variable layout. Raises ValueError with the reason on mismatch."""
    h = cdf.parse_header(buf)
    if h["version"] != 1:
        raise ValueError(f"not CDF-1 (version {h['version']})")
    if h["numrecs"] != 0:
        raise ValueError(f"numrecs {h['numrecs']} != 0")
    dims = dict(h["dims"])
    for d, want in (("time", N_TIME), ("range", N_RANGE), ("sweep", 1)):
        if dims.get(d) != want:
            raise ValueError(f"dim {d}={dims.get(d)} != {want}")
    g = h["gatts"]
    if g.get("source") != "EDGE" or g.get("instrument_name") != "9100SAN" or g.get("institution") != "EEC":
        raise ValueError(f"global attrs source={g.get('source')!r} instrument={g.get('instrument_name')!r}")
    if not str(g.get("Conventions", "")).startswith("Cf/Radial"):
        raise ValueError("Conventions not Cf/Radial")
    v = h["vars"]
    moments = [n for n in h["order"] if v[n]["dims"] == ["time", "range"]]
    if not moments:
        raise ValueError("no [time, range] variables")
    meta_len = min(v[n]["begin"] for n in moments)
    if meta_len > len(buf):
        raise ValueError(f"prefix too short: need {meta_len} bytes, have {len(buf)}")
    end = max(v[n]["begin"] + v[n]["vsize"] for n in h["order"])
    if file_size is not None and end != file_size:
        raise ValueError(f"last variable ends at {end}, file size {file_size}")
    if file_size is not None and file_size != FILE_SIZE:
        raise ValueError(f"file size {file_size} != {FILE_SIZE}")
    layout = {}
    for name, (_sid, scale, units, _rng) in SERIES.items():
        if name not in v:
            raise ValueError(f"missing variable {name}")
        x = v[name]
        if x["type"] != "short" or x["dims"] != ["time", "range"]:
            raise ValueError(f"{name} type {x['type']} dims {x['dims']}")
        if x["vsize"] != N_TIME * N_RANGE * 2:
            raise ValueError(f"{name} vsize {x['vsize']}")
        a = x["attrs"]
        if a.get("_FillValue") != (FILL,):
            raise ValueError(f"{name} _FillValue {a.get('_FillValue')}")
        if a.get("scale_factor") != (F32(scale),):
            raise ValueError(f"{name} scale_factor {a.get('scale_factor')}")
        if a.get("add_offset", (0.0,)) != (0.0,):
            raise ValueError(f"{name} add_offset {a.get('add_offset')}")
        if a.get("units") != units:
            raise ValueError(f"{name} units {a.get('units')!r}")
        if x["begin"] < meta_len or (file_size is not None and x["begin"] + x["vsize"] > file_size):
            raise ValueError(f"{name} begin {x['begin']} out of range")
        layout[name] = (x["begin"], x["vsize"])

    def val(n):
        x = v[n]
        return cdf.decode_values(x, buf[x["begin"]:x["begin"] + x["vsize"]])

    fa = val("fixed_angle")
    if len(fa) != 1 or fa[0] != 2.0:
        raise ValueError(f"fixed_angle {fa}")
    if _text(val("sweep_mode")) != "ppi":
        raise ValueError(f"sweep_mode {_text(val('sweep_mode'))!r}")
    if _text(val("prt_mode")) != "fixed":
        raise ValueError(f"prt_mode {_text(val('prt_mode'))!r}")
    if _text(val("polarization_mode")) != "hv_sim":
        raise ValueError(f"polarization_mode {_text(val('polarization_mode'))!r}")
    for n, want in (("prt", PRT), ("pulse_width", PULSE_WIDTH), ("n_samples", N_SAMPLES), ("prt_ratio", 1.0)):
        vals = set(val(n))
        if vals != {want}:
            raise ValueError(f"{n} values {sorted(vals)[:4]} != {want}")
    rng = val("range")
    for i, r in enumerate(rng):
        if r != 62.5 + 125.0 * i:
            raise ValueError(f"range[{i}]={r}")
    el = val("elevation")
    if not all(1.9 <= e <= 2.1 for e in el):
        raise ValueError("elevation outside 1.9..2.1 deg")
    if val("sweep_start_ray_index") != (0,) or val("sweep_end_ray_index") != (N_TIME - 1,):
        raise ValueError("sweep ray index range")
    az = val("azimuth")
    if not all(0.0 <= a < 360.0 for a in az) or len(set(round(a) for a in az)) < 300:
        raise ValueError("azimuth coverage")
    if any(math.isnan(e) for e in el):
        raise ValueError("NaN elevation")
    tcs = _text(val("time_coverage_start"))
    return {"meta_len": meta_len, "layout": layout, "time_coverage_start": tcs,
            "header_size": h["header_size"]}


def check_block(name, data):
    """Semantic check of one big-endian moment block; returns stats dict."""
    n = N_TIME * N_RANGE
    if len(data) != 2 * n:
        raise ValueError(f"{name} block has {len(data)} bytes, want {2 * n}")
    vals = struct.unpack(">%dh" % n, data)
    lo, hi = SERIES[name][3]
    fill = 0
    bad = 0
    distinct = set()
    for x in vals:
        if x == FILL:
            fill += 1
        else:
            if x < lo or x > hi:
                bad += 1
            distinct.add(x)
    if bad:
        raise ValueError(f"{name}: {bad} codes outside {lo}..{hi}")
    return {"fill": fill, "distinct": len(distinct), "values": vals}
