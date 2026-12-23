#!/usr/bin/env python3
"""USGS 3DEP hydro-flattening breakline vertex Z (ESRI PolygonZ/PolyLineZ).

Pure standard library. Subcommands:
  discovery : candidates, headers, chunks, select
  download  : validate
  pipeline  : build, verify
  testing   : selftest

Shapefile layout (ESRI whitepaper, 1998): 100-byte main header (file code
9994 and file length in 16-bit words big-endian at 0 and 24; version 1000,
shape type, XY box, Z range, M range little-endian). Each record: 8-byte
big-endian header (record number, content length in 16-bit words) followed by
little-endian content. PolyLineZ (13) / PolygonZ (15) content: type, box
(4 doubles), nParts, nPoints, parts[nParts], points[nPoints] (X,Y doubles),
Zmin, Zmax, Z[nPoints], then the optional block Mmin, Mmax, M[nPoints].
Only Z[nPoints] is emitted.
"""
import argparse
import collections
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "usgs_3dep_hydroflattening_breakline_vertex_z_f64"
SERIES_ID = "breakline_vertex_z_m_f64"
Z_TYPES = (13, 15)
MIN_SIZE = 500_000
MAX_SIZE = 15_000_000
Z_LO, Z_HI = -100.0, 4500.0          # plausible orthometric heights in metres
NODATA_BELOW = -1e38                 # ESRI "no data" convention
MAX_EXCLUDED_FRAC = 0.01
MIN_VALUES = 1000        # sample-level degeneracy rule (build skips, verify re-checks)
MIN_DISTINCT = 20
MAX_TOP_SHARE = 0.80
MAX_INT_SHARE = 0.5      # whole-metre tick rule: share of z == floor(z)
MIN_RUNS = 50            # run-count rule: runs >= max(MIN_RUNS, n / RUNS_PER)
RUNS_PER = 1000


def degenerate_reason(zs):  # noqa: E302
    """Sample-level rule shared by build (skip) and verify (re-check)."""
    n = len(zs)
    if n < MIN_VALUES:
        return f"fewer_than_{MIN_VALUES}_values"
    c = collections.Counter(zs)
    if len(c) < MIN_DISTINCT:
        return f"fewer_than_{MIN_DISTINCT}_distinct"
    if c.most_common(1)[0][1] / n >= MAX_TOP_SHARE:
        return "top_value_share_ge_0.80"
    return None
EXCLUDE_DIR_RE = re.compile(
    r"(^|[^a-z])(old|pilot|backup|bak|superseded|archive|archived|previous|"
    r"prelim|preliminary|draft|test|copy|temp|tmp|obsolete|original|"
    r"unedited|qc|delete|deprecated)([^a-z]|$)", re.I)
# non-hydro breakline layers (bridges, culverts, roads, soft/structure lines)
# and bathymetric layers are not water-surface hydro-flattening breaklines
NON_HYDRO_RE = re.compile(r"bridge|culvert|struct|strucuture|road|soft|bathy|overpass|"
                          r"building|(^|[^a-z])dams?([^a-z]|$)", re.I)
SOURCES_COLS = ["key", "project", "subproject", "size", "etag", "last_modified",
                "shape_type", "zmin", "zmax", "hunit", "vunit", "unit_basis",
                "shx_size", "shx_etag", "prj_size", "prj_etag",
                "probe_z", "probe_lattice", "probe_regime"]


# --------------------------------------------------------------------------
# shapefile primitives (build path: sequential walk of the .shp)
# --------------------------------------------------------------------------
class ShpError(Exception):
    pass


def parse_main_header(b):
    if len(b) < 100:
        raise ShpError("short header")
    code, = struct.unpack(">i", b[0:4])
    flen_words, = struct.unpack(">i", b[24:28])
    version, stype = struct.unpack("<ii", b[28:36])
    box = struct.unpack("<8d", b[36:100])
    if code != 9994 or version != 1000:
        raise ShpError(f"bad magic code={code} version={version}")
    return {"file_bytes": flen_words * 2, "shape_type": stype,
            "xmin": box[0], "ymin": box[1], "xmax": box[2], "ymax": box[3],
            "zmin": box[4], "zmax": box[5]}


def record_z(content, expect_type, full=True):
    """Return (shape_type, z_tuple or None) for one record content."""
    stype, = struct.unpack_from("<i", content, 0)
    if stype == 0:
        return 0, None
    if stype != expect_type:
        raise ShpError(f"record type {stype} != file type {expect_type}")
    nparts, npts = struct.unpack_from("<ii", content, 36)
    if nparts < 1 or npts < 1 or nparts > npts:
        raise ShpError(f"bad counts parts={nparts} points={npts}")
    zoff = 44 + 4 * nparts + 16 * npts + 16
    base = zoff + 8 * npts
    if len(content) not in (base, base + 16 + 8 * npts):
        raise ShpError(f"content length {len(content)} matches neither "
                       f"{base} (no M) nor {base + 16 + 8 * npts} (with M)")
    if not full:
        return stype, None
    return stype, struct.unpack_from(f"<{npts}d", content, zoff)


def walk_records(b, expect_type, allow_truncated=False):
    """Yield (record_number, z_tuple|None) by walking record headers."""
    h = parse_main_header(b)
    end = h["file_bytes"] if not allow_truncated else len(b)
    if not allow_truncated and h["file_bytes"] != len(b):
        raise ShpError(f"header length {h['file_bytes']} != file size {len(b)}")
    p = 100
    expect_num = 1
    while p < end:
        if p + 8 > end:
            if allow_truncated:
                return
            raise ShpError("truncated record header")
        num, clen = struct.unpack_from(">ii", b, p)
        n = clen * 2
        if p + 8 + n > end:
            if allow_truncated:
                return
            raise ShpError("truncated record content")
        if num != expect_num:
            raise ShpError(f"record number {num} != {expect_num}")
        _, z = record_z(b[p + 8:p + 8 + n], expect_type)
        yield num, z
        expect_num += 1
        p += 8 + n


def classify_record(z):
    """'ok', 'nodata' (non-finite / ESRI no-data) or 'zero' (all 0.0)."""
    if any((not math.isfinite(v)) or v < NODATA_BELOW for v in z):
        return "nodata"
    if all(v == 0.0 for v in z):
        return "zero"
    return "ok"


def decimals_exact(v, maxd=6):
    """Smallest d <= maxd with round(v, d) == v exactly, else None."""
    for d in range(maxd + 1):
        if round(v, d) == v:
            return d
    return None


LATTICE_TOL = 1e-9  # absolute; float64 ulp at 4500 m is ~9e-13


def on_mm_lattice(v):
    """True when v is within LATTICE_TOL of a multiple of 0.001 (a value
    written with at most 3 decimals, possibly carrying float round-off such
    as 108.82000000000001 or 39.771999999997206)."""
    return abs(v - round(v, 3)) <= LATTICE_TOL


def lattice_share(values):
    return sum(1 for v in values if on_mm_lattice(v)) / max(1, len(values))


def regime_of(values):
    """'lattice' (>= 99% of values on the 0.001 lattice), 'full' (<= 1%:
    full-precision interpolated or unit-converted doubles) or 'mixed'."""
    s = lattice_share(values)
    return "lattice" if s >= 0.99 else ("full" if s <= 0.01 else "mixed")


PLACEHOLDER_MARGIN = 1.0   # metres


def is_placeholder_record(z):
    """A kept record that mixes exact 0.0 Z with non-zero Z, where 0.0 lies
    more than PLACEHOLDER_MARGIN outside the range of the non-zero Z (e.g. a
    lake ring at 1165.813 m with a few 0.0 vertices): vendor placeholders."""
    nz = [v for v in z if v != 0.0]
    if not nz or len(nz) == len(z):
        return False
    return min(nz) > PLACEHOLDER_MARGIN or max(nz) < -PLACEHOLDER_MARGIN


def skip_reason(zs, regime, placeholder_recs=0):
    """Whole-file rule shared by build (skip) and verify (re-check): any
    placeholder-zero record contaminates the file; then the degeneracy rule,
    then the full-file number regime (the record probes at selection time
    only saw part of each file), then the whole-metre tick and run-count
    rules."""
    if placeholder_recs:
        return f"placeholder_zero_vertices_in_{placeholder_recs}_records"
    why = degenerate_reason(zs)
    if why is None and regime_of(zs) != regime:
        why = f"regime_{regime_of(zs)}_lattice_share_{lattice_share(zs):.4f}"
    if why is None:
        why = tick_run_reason(zs)
    return why


def int_share(zs):
    return sum(1 for v in zs if v == math.floor(v)) / len(zs)


def value_runs(zs):
    return 1 + sum(1 for i in range(1, len(zs)) if zs[i] != zs[i - 1])


def tick_run_reason(zs):
    """Whole-file rules shared by build (skip) and verify (re-check):
    a stream of mostly whole-metre doubles is a different tick lattice from
    the cm/mm decimal regime; a stream with very few value runs is a
    handful of constant levels (degenerate)."""
    n = len(zs)
    ish = int_share(zs)
    if ish >= MAX_INT_SHARE:
        return f"whole_metre_tick_integer_share_{ish:.4f}"
    k = max(MIN_RUNS, n / RUNS_PER)
    if value_runs(zs) < k:
        return f"fewer_than_{math.ceil(k)}_value_runs"
    return None


# --------------------------------------------------------------------------
# .prj units
# --------------------------------------------------------------------------
UNIT_RE = re.compile(r'UNIT\["([^"]+)",\s*([0-9.eE+-]+)\]')


def prj_units(text):
    """Return (horizontal_unit, vertical_unit) names from ESRI WKT.

    horizontal = linear UNIT of the PROJCS (the last UNIT before any VERTCS
    that is not the angular GEOGCS unit); vertical = UNIT inside VERTCS."""
    text = text.strip()
    if not text:
        return None, None
    vpos = text.find("VERTCS[")
    horiz = text if vpos < 0 else text[:vpos]
    vert = "" if vpos < 0 else text[vpos:]
    hunit = None
    if horiz.startswith("PROJCS["):
        units = UNIT_RE.findall(horiz)
        lin = [u for u in units if u[0].lower() not in ("degree", "radian", "grad")]
        if lin:
            hunit = lin[-1][0]
    elif horiz.startswith("GEOGCS["):
        hunit = "Degree"
    vunit = None
    if vert:
        units = UNIT_RE.findall(vert)
        if units:
            vunit = units[-1][0]
    return hunit, vunit


def is_metre(u):
    return u is not None and u.lower() in ("meter", "metre", "meters", "metres")


def unit_decision(prj_text):
    """Return (accept, basis, hunit, vunit)."""
    hunit, vunit = prj_units(prj_text)
    if vunit is not None and is_metre(vunit) and hunit is not None and \
            ("foot" in hunit.lower() or "feet" in hunit.lower()):
        # a 'Meter' VERTCS under a foot PROJCS is not reliable metre evidence:
        # every pinned file with this pairing (IL_BondCo_2015,
        # IL_WestCentral_2017, FL_PeaceRiver_2014) stores feet values.
        return False, "vertcs_metre_projcs_foot_inconsistent", hunit, vunit
    if vunit is not None:
        return is_metre(vunit), ("vertcs_metre" if is_metre(vunit) else "vertcs_not_metre"), hunit, vunit
    if is_metre(hunit):
        return True, "projcs_metre_no_vertcs", hunit, vunit
    return False, "no_metre_evidence", hunit, vunit


# --------------------------------------------------------------------------
# discovery
# --------------------------------------------------------------------------
def split_key(key):
    parts = key.split("/")
    i = parts.index("breaklines")
    project = parts[3]
    sub = parts[4] if i >= 5 else ""
    tail = parts[i + 1:]
    return project, sub, tail


def read_tsv(path):
    with open(path) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        return [dict(zip(hdr, line.rstrip("\n").split("\t"))) for line in f if line.strip()]


def write_tsv(path, cols, rows):
    with open(path, "w") as f:
        f.write("\t".join(cols) + "\n")
        for r in rows:
            # never write empty fields: bash `read` collapses adjacent tabs
            f.write("\t".join((str(r[c]) if str(r[c]) != "" else "-") for c in cols) + "\n")


def stem_of(key):
    return hashlib.md5(key.encode()).hexdigest()[:16]


def cmd_candidates(a):
    keys = {}
    for line in open(a.keys):
        k, size, etag, lm = line.rstrip("\n").split("\t")
        keys[k] = (int(size), etag, lm)
    rows, seen = [], {}
    stats = collections.Counter()
    for k in sorted(keys):
        if not k.lower().endswith(".shp"):
            continue
        stats["shp"] += 1
        size, etag, lm = keys[k]
        project, sub, tail = split_key(k)
        if any(EXCLUDE_DIR_RE.search(t) for t in tail):
            stats["excluded_name"] += 1
            continue
        if any(NON_HYDRO_RE.search(t) for t in tail):
            stats["excluded_non_hydro"] += 1
            continue
        if not (MIN_SIZE <= size <= MAX_SIZE):
            stats["excluded_size"] += 1
            continue
        stem = k[:-4]
        if stem + ".prj" not in keys or stem + ".shx" not in keys:
            stats["excluded_no_prj_or_shx"] += 1
            continue
        dkey = (size, etag)
        if dkey in seen:
            stats["excluded_duplicate"] += 1
            continue
        seen[dkey] = k
        rows.append({"key": k, "size": size, "etag": etag, "last_modified": lm,
                     "project": project, "subproject": sub,
                     "shx_size": keys[stem + ".shx"][0], "shx_etag": keys[stem + ".shx"][1],
                     "prj_size": keys[stem + ".prj"][0], "prj_etag": keys[stem + ".prj"][1]})
    write_tsv(a.out, ["key", "size", "etag", "last_modified", "project", "subproject",
                      "shx_size", "shx_etag", "prj_size", "prj_etag"], rows)
    print("candidates", dict(stats), "kept", len(rows),
          "projects", len({r["project"] for r in rows}))


def cmd_headers(a):
    rows = read_tsv(a.candidates)
    out = []
    stats = collections.Counter()
    for r in rows:
        s = stem_of(r["key"])
        hp = os.path.join(a.probe_dir, s + ".head")
        pp = os.path.join(a.probe_dir, s + ".prj")
        st = "ok"
        h = {"shape_type": "", "zmin": "", "zmax": ""}
        try:
            b = open(hp, "rb").read()
            hh = parse_main_header(b)
            h = hh
            if hh["file_bytes"] != int(r["size"]):
                st = "size_mismatch"
            elif hh["shape_type"] not in Z_TYPES:
                st = f"type_{hh['shape_type']}"
            elif hh["zmin"] < NODATA_BELOW and hh["zmax"] < NODATA_BELOW:
                pass  # header Z box left unset (-DBL_MAX) by some writers: decided by the record probe
            elif not (math.isfinite(hh["zmin"]) and math.isfinite(hh["zmax"])):
                st = "z_nonfinite"
            elif abs(hh["zmin"]) < 1e-6 or abs(hh["zmax"]) < 1e-6:
                st = "z_zero_present"
            elif hh["zmin"] >= hh["zmax"]:
                st = "z_constant"
            elif hh["zmin"] < Z_LO or hh["zmax"] > Z_HI:
                st = "z_out_of_range"
        except (OSError, ShpError) as e:
            st = "header_error"
        prj = open(pp, errors="replace").read() if os.path.exists(pp) else ""
        acc, basis, hunit, vunit = unit_decision(prj)
        if st == "ok" and not acc:
            st = "unit_" + basis
        stats[st] += 1
        out.append(dict(r, shape_type=h["shape_type"], zmin=h["zmin"], zmax=h["zmax"],
                        hunit=hunit or "", vunit=vunit or "", unit_basis=basis, status=st))
    write_tsv(a.out, list(rows[0].keys()) + ["shape_type", "zmin", "zmax", "hunit", "vunit",
                                             "unit_basis", "status"], out)
    print("headers", dict(stats))


def cmd_chunks(a):
    rows = [r for r in read_tsv(a.headers) if r["status"] == "ok"]
    out = []
    stats = collections.Counter()
    for r in rows:
        cp = os.path.join(a.probe_dir, stem_of(r["key"]) + ".chunk")
        st, zs, nrec, regime = "ok", [], 0, ""
        dec = collections.Counter()
        try:
            b = open(cp, "rb").read()
            for _, z in walk_records(b, int(r["shape_type"]), allow_truncated=True):
                nrec += 1
                if z is None:
                    continue
                c = classify_record(z)
                if c != "ok":
                    st = "probe_" + c
                    break
                zs.extend(z)
        except (OSError, ShpError) as e:
            st = "probe_error"
        if st == "ok":
            if len(zs) < 50:
                st = "probe_few_z"
            else:
                regime = regime_of(zs)
                for v in zs:
                    dec[decimals_exact(v)] += 1
        stats[st] += 1
        if st == "ok":
            stats["regime_" + regime] += 1
        out.append(dict(r, probe_records=nrec, probe_z=len(zs), probe_regime=regime,
                        probe_distinct=len(set(zs)),
                        probe_lattice=round(lattice_share(zs), 4) if zs else "",
                        probe_dec=";".join(f"{k}:{v}" for k, v in sorted(dec.items(), key=lambda kv: (kv[0] is None, kv[0] or 0))),
                        status=st))
    cols = list(rows[0].keys()) + ["probe_records", "probe_z", "probe_regime", "probe_distinct", "probe_lattice", "probe_dec"]
    cols.remove("status")
    write_tsv(a.out, cols + ["status"], out)
    print("chunks", dict(stats))


WINDOW_FRACS = (0.25, 0.5, 0.75, 1.0)
WINDOW_BYTES = 32768


def needs_windows(r):
    return (r["status"] == "ok" and r["probe_regime"] == "lattice") or r["status"] == "probe_few_z"


def cmd_windows(a):
    """For each record-probe survivor, plan byte windows that start at record
    boundaries taken from its .shx (records at ~25/50/75/100% of the file
    whose content fits in the window)."""
    rows = read_tsv(a.probed)
    with open(a.out, "w") as f:
        for r in rows:
            if not needs_windows(r):
                continue
            sp = os.path.join(a.probe_dir, stem_of(r["key"]) + ".shx")
            if not os.path.exists(sp):
                continue
            offs = shx_offsets(open(sp, "rb").read())
            size = int(r["size"])
            used = set()
            for wi, frac in enumerate(WINDOW_FRACS):
                i = min(len(offs) - 1, int(frac * len(offs)))
                # nearest record (searching backwards from the target) that fits
                j = i
                while j >= 0 and (offs[j][1] + 8 > WINDOW_BYTES or j in used):
                    j -= 1
                if j < 0:
                    continue
                used.add(j)
                off = offs[j][0]
                end = min(size, off + WINDOW_BYTES) - 1
                f.write(f"{r['key']}\t{r['etag']}\t{off}\t{end}\t{stem_of(r['key'])}.w{wi}\n")


def walk_window(b, expect_type):
    """Walk complete records in a byte window that starts at a record header."""
    p = 0
    while p + 8 <= len(b):
        _, clen = struct.unpack_from(">ii", b, p)
        n = clen * 2
        if p + 8 + n > len(b):
            return
        _, z = record_z(b[p + 8:p + 8 + n], expect_type)
        yield z
        p += 8 + n


def cmd_refine(a):
    rows = read_tsv(a.probed)
    stats = collections.Counter()
    for r in rows:
        if not needs_windows(r):
            continue
        zs = []
        st = "ok"
        try:
            b = open(os.path.join(a.probe_dir, stem_of(r["key"]) + ".chunk"), "rb").read()
            for _, z in walk_records(b, int(r["shape_type"]), allow_truncated=True):
                if z is not None:
                    zs.extend(z)
            for wi in range(len(WINDOW_FRACS)):
                wp = os.path.join(a.probe_dir, f"{stem_of(r['key'])}.w{wi}")
                if not os.path.exists(wp):
                    continue
                for z in walk_window(open(wp, "rb").read(), int(r["shape_type"])):
                    if z is None:
                        continue
                    c = classify_record(z)
                    if c != "ok":
                        st = "probe_" + c
                    zs.extend(z)
        except (OSError, ShpError):
            st = "probe_error"
        if st == "ok" and len(zs) < 50:
            st = "probe_few_z"
        r["probe_z"] = len(zs)
        r["probe_distinct"] = len(set(zs))
        r["probe_lattice"] = round(lattice_share(zs), 4) if zs else ""
        r["probe_regime"] = regime_of(zs) if st == "ok" else ""
        r["status"] = st
        stats[st + ("_" + r["probe_regime"] if st == "ok" else "")] += 1
    write_tsv(a.out, list(rows[0].keys()), rows)
    print("refine", dict(stats))


def cmd_select(a):
    rows = [r for r in read_tsv(a.probed) if r["status"] == "ok" and r["probe_regime"] == a.regime]
    by_sub = collections.defaultdict(list)
    for r in rows:
        by_sub[(r["project"], r["subproject"])].append(r)
    # one file per subproject: the largest (ties -> key order)
    per_sub = [sorted(v, key=lambda r: (-int(r["size"]), r["key"]))[0] for v in by_sub.values()]
    by_proj = collections.defaultdict(list)
    for r in per_sub:
        by_proj[r["project"]].append(r)
    chosen = []
    for proj, v in sorted(by_proj.items()):
        v.sort(key=lambda r: r["subproject"])
        if len(v) <= a.per_project:
            chosen.extend(v)
        else:  # evenly spaced subprojects in name order
            n = len(v)
            chosen.extend(v[int((i + 0.5) * n / a.per_project)] for i in range(a.per_project))
    chosen.sort(key=lambda r: r["key"])
    if len({local_name(r["key"]) for r in chosen}) != len(chosen):
        raise SystemExit("local name collision")
    total = sum(int(r["size"]) + int(r["shx_size"]) + int(r["prj_size"]) for r in chosen)
    if total > a.max_bytes:
        raise SystemExit(f"selection {total} bytes exceeds {a.max_bytes}")
    write_tsv(a.out, SOURCES_COLS, chosen)
    print("select regime", a.regime, "files", len(chosen), "projects", len(by_proj),
          "bytes", total, "types", dict(collections.Counter(r["shape_type"] for r in chosen)),
          "unit_basis", dict(collections.Counter(r["unit_basis"] for r in chosen)))


# --------------------------------------------------------------------------
# download validation
# --------------------------------------------------------------------------
def local_name(key):
    project, sub, tail = split_key(key)
    stem = "__".join([project, sub] + tail)[:-4]
    return re.sub(r"[^A-Za-z0-9._-]", "_", stem)


def load_sources(path):
    return read_tsv(path)


def cmd_validate(a):
    src = {r["key"]: r for r in load_sources(a.sources)}[a.key]
    shp = open(a.shp, "rb").read()
    h = parse_main_header(shp)
    if len(shp) != int(src["size"]) or h["file_bytes"] != len(shp):
        raise SystemExit(f"size mismatch {a.shp}")
    if str(h["shape_type"]) != src["shape_type"]:
        raise SystemExit(f"shape type mismatch {a.shp}")
    nrec = sum(1 for _ in walk_records(shp, h["shape_type"]))
    shx = open(a.shx, "rb").read()
    hx = parse_main_header(shx)
    if hx["file_bytes"] != len(shx) or (len(shx) - 100) // 8 != nrec or (len(shx) - 100) % 8:
        raise SystemExit(f"shx does not match shp records {a.shx}")
    acc, basis, _, _ = unit_decision(open(a.prj, errors="replace").read())
    if not acc or basis != src["unit_basis"]:
        raise SystemExit(f"prj unit check failed {a.prj}: {basis}")
    print(f"valid {os.path.basename(a.shp)} type={h['shape_type']} records={nrec} unit={basis}")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------
def paths(a):
    root = os.path.join(a.repo_root, a.data_dir)
    return {
        "root": root,
        "dl": os.path.join(root, "downloads", DATASET_ID, "files"),
        "samples": os.path.join(root, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(root, "index", DATASET_ID),
        "filtered": os.path.join(root, "filtered", DATASET_ID),
    }


def f64_minmax(zs):
    return min(zs), max(zs)


def cmd_build(a):
    P = paths(a)
    srcs = load_sources(a.sources)
    os.makedirs(P["samples"], exist_ok=True)
    os.makedirs(P["index"], exist_ok=True)
    os.makedirs(P["filtered"], exist_ok=True)
    for f in os.listdir(P["samples"]):
        if f.endswith(".bin"):
            os.remove(os.path.join(P["samples"], f))
    rows, hashes, skipped = [], {}, []
    tot_vals = tot_bytes = 0
    for s in srcs:
        name = local_name(s["key"])
        shp = open(os.path.join(P["dl"], name + ".shp"), "rb").read()
        h = parse_main_header(shp)
        stype = h["shape_type"]
        zs = []
        cnt = collections.Counter()
        excl_vertices = 0
        for _, z in walk_records(shp, stype):
            if z is None:
                cnt["null"] += 1
                continue
            c = classify_record(z)
            cnt[c] += 1
            if c != "ok":
                excl_vertices += len(z)
                continue
            if is_placeholder_record(z):
                cnt["placeholder"] += 1
            zs.extend(z)
        if not zs:
            raise SystemExit(f"{name}: no Z values")
        frac = excl_vertices / (excl_vertices + len(zs))
        if frac > MAX_EXCLUDED_FRAC:
            raise SystemExit(f"{name}: excluded vertex fraction {frac:.4f} > {MAX_EXCLUDED_FRAC}")
        why = skip_reason(zs, a.regime, cnt["placeholder"])
        if why:
            skipped.append({"key": s["key"], "name": name, "reason": why, "values": len(zs),
                            "distinct": len(set(zs))})
            print(f"skip {name}: {why} (values={len(zs)} distinct={len(set(zs))})")
            continue
        data = struct.pack(f"<{len(zs)}d", *zs)
        sha = hashlib.sha256(data).hexdigest()
        if sha in hashes:
            raise SystemExit(f"{name}: duplicate payload of {hashes[sha]}")
        hashes[sha] = name
        out = os.path.join(P["samples"], name + ".bin")
        with open(out, "wb") as f:
            f.write(data)
        zmin, zmax = f64_minmax(zs)
        top = collections.Counter(zs).most_common(1)[0][1] / len(zs)
        reg = lattice_share(zs)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, P["root"]),
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(data), "value_count": len(zs),
            "source_key": s["key"], "source_etag": s["etag"], "project": s["project"],
            "subproject": s["subproject"], "shape_type": stype,
            "unit_basis": s["unit_basis"], "records_ok": cnt["ok"],
            "records_null": cnt["null"], "records_zero_excluded": cnt["zero"],
            "records_nodata_excluded": cnt["nodata"], "excluded_vertices": excl_vertices,
            "distinct_values": len(set(zs)), "top_value_share": round(top, 6),
            "mm_lattice_share": round(reg, 6),
            "eq_prev_share": round(sum(1 for i in range(1, len(zs)) if zs[i] == zs[i - 1]) / max(1, len(zs) - 1), 6),
            "min": zmin, "max": zmax, "sha256": sha,
        }
        rows.append(row)
        tot_vals += len(zs)
        tot_bytes += len(data)
        print(f"sample {name} type={stype} z={len(zs)} distinct={row['distinct_values']} "
              f"top={top:.3f} lattice={reg:.4f} excl={excl_vertices} range=[{zmin:.3f},{zmax:.3f}]")
    with open(os.path.join(P["index"], "samples.jsonl"), "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    write_tsv(os.path.join(P["filtered"], "skipped_degenerate.tsv"),
              ["key", "name", "reason", "values", "distinct"], skipped)
    summ = {"samples": len(rows), "values": tot_vals, "bytes": tot_bytes,
            "median_values": sorted(r["value_count"] for r in rows)[len(rows) // 2],
            "skipped_degenerate": len(skipped)}
    with open(os.path.join(P["filtered"], "build_summary.json"), "w") as f:
        json.dump(summ, f, indent=1)
    print("build_summary", json.dumps(summ))


# --------------------------------------------------------------------------
# verify (independent path: record offsets from the .shx index, numpy-free
# array module decode instead of struct, separate degeneracy checks)
# --------------------------------------------------------------------------
def shx_offsets(shx):
    import array
    if len(shx) < 100 or (len(shx) - 100) % 8:
        raise SystemExit("bad shx length")
    arr = array.array("i")
    arr.frombytes(shx[100:])
    if sys.byteorder == "little":
        arr.byteswap()  # shx entries are big-endian
    return [(arr[i] * 2, arr[i + 1] * 2) for i in range(0, len(arr), 2)]


def verify_one(shp, shx, regime_needed):
    import array
    stype = int.from_bytes(shp[32:36], "little")
    if int.from_bytes(shp[0:4], "big") != 9994 or int.from_bytes(shp[24:28], "big") * 2 != len(shp):
        raise SystemExit("bad shp header")
    out = array.array("d")
    excl = 0
    nzero = nnod = nph = 0
    for off, clen in shx_offsets(shx):
        if int.from_bytes(shp[off + 4:off + 8], "big") * 2 != clen:
            raise SystemExit(f"shx/shp content length disagree at {off}")
        c = memoryview(shp)[off + 8:off + 8 + clen]
        t = int.from_bytes(c[0:4], "little")
        if t == 0:
            continue
        if t != stype:
            raise SystemExit("mixed record types")
        nparts = int.from_bytes(c[36:40], "little", signed=True)
        npts = int.from_bytes(c[40:44], "little", signed=True)
        z0 = 44 + 4 * nparts + 16 * npts + 16
        za = array.array("d")
        za.frombytes(c[z0:z0 + 8 * npts])
        if sys.byteorder != "little":
            za.byteswap()
        if len(za) != npts:
            raise SystemExit("short Z block")
        if any(v != v or v in (math.inf, -math.inf) or v < NODATA_BELOW for v in za):
            nnod += 1
            excl += npts
            continue
        if not any(za):
            nzero += 1
            excl += npts
            continue
        if 0.0 in za:
            nonzero = [v for v in za if v]
            if min(nonzero) > 1.0 or max(nonzero) < -1.0:
                nph += 1
        out.extend(za)
    return stype, out, excl, nzero, nnod, nph


def cmd_verify(a):
    import array
    P = paths(a)
    srcs = load_sources(a.sources)
    idx = [json.loads(l) for l in open(os.path.join(P["index"], "samples.jsonl"))]
    by_path = {r["sample_path"]: r for r in idx}
    if len(by_path) != len(idx):
        raise SystemExit("duplicate index rows")
    on_disk = sorted(f for f in os.listdir(P["samples"]) if f.endswith(".bin"))
    if len(on_disk) != len(idx):
        raise SystemExit(f"{len(on_disk)} sample files on disk != {len(idx)} index rows")
    nskip = 0
    tot_bytes = tot_vals = 0
    shas = set()
    counts = []
    units = collections.Counter()
    for s in srcs:
        name = local_name(s["key"])
        base = os.path.join(P["dl"], name)
        prj = open(base + ".prj", errors="replace").read()
        acc, basis, hunit, vunit = unit_decision(prj)
        if not acc:
            raise SystemExit(f"{name}: unit check failed ({basis}, h={hunit}, v={vunit})")
        units[basis] += 1
        stype, z, excl, nzero, nnod, nph = verify_one(open(base + ".shp", "rb").read(),
                                                 open(base + ".shx", "rb").read(), a.regime)
        if stype not in Z_TYPES:
            raise SystemExit(f"{name}: shape type {stype}")
        if excl / (excl + len(z)) > MAX_EXCLUDED_FRAC:
            raise SystemExit(f"{name}: excluded fraction too high")
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name + ".bin")
        row = by_path.get(rel)
        why = skip_reason(list(z), a.regime, nph)
        if row is None:
            if why is None:
                raise SystemExit(f"{name}: not emitted although it passes the degeneracy rule")
            print(f"skipped_ok {name}: {why}")
            nskip += 1
            continue
        if why is not None:
            raise SystemExit(f"{name}: emitted but degenerate ({why})")
        raw = open(os.path.join(P["root"], rel), "rb").read()
        if sys.byteorder == "little":
            expect = z.tobytes()
        else:
            zz = array.array("d", z); zz.byteswap(); expect = zz.tobytes()
        if raw != expect:
            raise SystemExit(f"{name}: sample bytes differ from independent decode")
        n = len(z)
        sha = hashlib.sha256(raw).hexdigest()
        if sha != row["sha256"] or sha in shas:
            raise SystemExit(f"{name}: sha mismatch or duplicate")
        shas.add(sha)
        if row["value_count"] != n or row["sample_size_bytes"] != 8 * n or row["element_size_bytes"] != 8:
            raise SystemExit(f"{name}: index counts wrong")
        for k, v in (("numeric_kind", "float"), ("bit_width", 64), ("endianness", "little"),
                     ("float_format", "ieee754"), ("dataset_id", DATASET_ID), ("series_id", SERIES_ID)):
            if row[k] != v:
                raise SystemExit(f"{name}: index {k}={row[k]}")
        if n < 1000:
            raise SystemExit(f"{name}: only {n} values")
        c = collections.Counter(z)
        top = c.most_common(1)[0][1] / n
        if top >= 0.80:
            raise SystemExit(f"{name}: top value share {top:.3f} >= 0.80")
        if len(c) < 20:
            raise SystemExit(f"{name}: only {len(c)} distinct values")
        zl = z.tolist()
        nint = sum(1 for v in zl if float(v).is_integer())
        if nint / n >= 0.5:
            raise SystemExit(f"{name}: whole-metre integer share {nint / n:.4f} >= 0.5")
        runs = 1 + sum(1 for x, y in zip(zl, zl[1:]) if x != y)
        if runs < max(50, n / 1000):
            raise SystemExit(f"{name}: only {runs} value runs in {n} values")
        lo, hi = min(z), max(z)
        if lo < Z_LO or hi > Z_HI:
            raise SystemExit(f"{name}: values outside [{Z_LO},{Z_HI}] m: {lo}..{hi}")
        if lo != row["min"] or hi != row["max"]:
            raise SystemExit(f"{name}: index min/max mismatch")
        ls = lattice_share(z)
        if a.regime == "lattice" and ls < 0.99:
            raise SystemExit(f"{name}: 0.001-lattice share {ls:.4f} < 0.99 (regime lattice)")
        if a.regime == "full" and ls > 0.01:
            raise SystemExit(f"{name}: 0.001-lattice share {ls:.4f} > 0.01 (regime full)")
        if row["records_zero_excluded"] != nzero or row["records_nodata_excluded"] != nnod:
            raise SystemExit(f"{name}: exclusion counts differ")
        print(f"ok {name} type={stype} unit={basis} h={hunit} v={vunit} n={n} distinct={len(c)} "
              f"top={top:.3f} int_share={nint / n:.4f} runs={runs} excl_zero_recs={nzero} excl_nodata_recs={nnod} range=[{lo:.3f},{hi:.3f}]")
        counts.append(n)
        tot_bytes += len(raw)
        tot_vals += n
    if len(counts) != len(idx) or len(counts) + nskip != len(srcs):
        raise SystemExit("index rows do not match sources minus skipped files")
    if len(counts) != a.expect_samples or tot_bytes != a.expect_bytes:
        raise SystemExit(f"manifest mismatch: samples {len(counts)} vs {a.expect_samples}, "
                         f"bytes {tot_bytes} vs {a.expect_bytes}")
    counts.sort()
    print("verify_summary", json.dumps({"samples": len(counts), "skipped_degenerate": nskip, "values": tot_vals, "bytes": tot_bytes,
                                         "median_values": counts[len(counts) // 2],
                                         "unit_basis": dict(units)}))


# --------------------------------------------------------------------------
# self-test on a synthetic PolygonZ / PolyLineZ file
# --------------------------------------------------------------------------
def make_shp(stype, records, with_m):
    """records: list of list-of-(x,y,z) per part (each record = list of parts)."""
    recs, shx = [], []
    off = 100
    for i, parts in enumerate(records, 1):
        if parts is None:
            content = struct.pack("<i", 0)
        else:
            pts = [p for part in parts for p in part]
            n = len(pts)
            idx, k = [], 0
            for part in parts:
                idx.append(k); k += len(part)
            xs = [p[0] for p in pts]; ys = [p[1] for p in pts]; zs = [p[2] for p in pts]
            content = struct.pack("<i4dii", stype, min(xs), min(ys), max(xs), max(ys), len(parts), n)
            content += struct.pack(f"<{len(idx)}i", *idx)
            content += b"".join(struct.pack("<2d", x, y) for x, y, _ in pts)
            content += struct.pack("<2d", min(zs), max(zs)) + struct.pack(f"<{n}d", *zs)
            if with_m:
                content += struct.pack("<2d", 0.0, 1.0) + struct.pack(f"<{n}d", *range(n))
        recs.append(struct.pack(">ii", i, len(content) // 2) + content)
        shx.append(struct.pack(">ii", off // 2, len(content) // 2))
        off += 8 + len(content)

    def header(total):
        return (struct.pack(">i", 9994) + b"\0" * 20 + struct.pack(">i", total // 2)
                + struct.pack("<ii", 1000, stype) + struct.pack("<8d", 0, 0, 1, 1, 1, 2, 0, 0))
    body = b"".join(recs)
    return header(100 + len(body)) + body, header(100 + 8 * len(shx)) + b"".join(shx)


def cmd_selftest(a):
    import random
    rnd = random.Random(7)
    for stype in Z_TYPES:
        for with_m in (False, True):
            recs, expect = [], []
            for r in range(40):
                if r == 5:
                    recs.append(None); continue
                parts = []
                for _ in range(rnd.randint(1, 3)):
                    lvl = round(rnd.uniform(1, 300), 2)
                    part = [(rnd.uniform(0, 1e6), rnd.uniform(0, 1e6), lvl + (0.01 * j if stype == 13 else 0.0))
                            for j in range(rnd.randint(4, 30))]
                    parts.append(part)
                if r == 9:  # zero placeholder record -> excluded
                    parts = [[(1.0, 2.0, 0.0)] * 5]
                if r == 11:  # ESRI no-data record -> excluded
                    parts = [[(1.0, 2.0, -1.7976931348623157e308)] * 4]
                recs.append(parts)
                if r not in (9, 11):
                    expect.extend(p[2] for part in parts for p in part)
            shp, shx = make_shp(stype, recs, with_m)
            got = []
            for _, z in walk_records(shp, stype):
                if z is not None and classify_record(z) == "ok":
                    got.extend(z)
            assert got == expect, "walk_records mismatch"
            st, z2, excl, nz, nn, nph = verify_one(shp, shx, "full")
            assert list(z2) == expect and nz == 1 and nn == 1 and nph == 0 and st == stype, "verify_one mismatch"
            # truncated walk (probe chunk) yields a prefix
            pre = [z for _, z in walk_records(shp[:5000], stype, allow_truncated=True)]
            assert 0 < len(pre) < 40
    # placeholder-zero records: flagged by both paths; near-sea-level zeros are not
    for zl, flag in (([1165.813] * 6 + [0.0, 0.0], True), ([0.5, 0.0, -0.3, 0.2], False),
                     ([-5.0, -4.0, 0.0], True), ([0.0] * 4, False), ([12.5, 0.0, 0.7], False)):
        shp, shx = make_shp(15, [[[(1.0, 2.0, v) for v in zl]], [[(0, 0, 3.0)] * 4]], False)
        assert is_placeholder_record(zl) is flag, zl
        assert (verify_one(shp, shx, "full")[5] == 1) is flag, zl
    # whole-metre tick and run-count rules
    ints = [float(rnd.randint(100, 2000)) for _ in range(3000)]
    assert tick_run_reason(ints) == "whole_metre_tick_integer_share_1.0000", tick_run_reason(ints)
    assert skip_reason(ints, "lattice").startswith("whole_metre_tick"), skip_reason(ints, "lattice")
    few = []
    for lvl in range(40):
        few.extend([round(10 + 1.237 * lvl, 3)] * 5000)
    assert tick_run_reason(few) == "fewer_than_200_value_runs", tick_run_reason(few)
    assert skip_reason(few, "lattice") == "fewer_than_200_value_runs"
    few_short = []
    for lvl in range(45):
        few_short.extend([round(50.11 + 0.37 * lvl, 2)] * 100)
    assert tick_run_reason(few_short) == "fewer_than_50_value_runs"
    cm = []
    for r in range(600):
        lvl = round(rnd.uniform(150, 300), 2)
        if r % 5 == 0:
            lvl = float(math.floor(lvl))
        cm.extend([lvl] * rnd.randint(5, 60))
    assert 0.1 < int_share(cm) < 0.5 and value_runs(cm) >= 500
    assert tick_run_reason(cm) is None and skip_reason(cm, "lattice") is None, skip_reason(cm, "lattice")
    # content length mismatch must be rejected
    shp, _ = make_shp(15, [[[(0, 0, 1.0)] * 4]], False)
    bad = shp[:100] + struct.pack(">ii", 1, struct.unpack(">i", shp[104:108])[0] + 4) + shp[108:] + b"\0" * 8
    bad = bad[:24] + struct.pack(">i", len(bad) // 2) + bad[28:]
    try:
        list(walk_records(bad, 15)); raise AssertionError("bad content length accepted")
    except ShpError:
        pass
    # prj units
    oneida = 'PROJCS["x",GEOGCS["g",DATUM["d",SPHEROID["s",1,2]],PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],PROJECTION["Lambert_Conformal_Conic"],UNIT["Foot_US",0.3048006096012192]],VERTCS["NAVD_1988",VDATUM["v"],PARAMETER["Vertical_Shift",0.0],UNIT["Foot_US",0.3048006096012192]]'
    assert unit_decision(oneida)[:2] == (False, "vertcs_not_metre")
    utm = 'PROJCS["NAD_1983_UTM_Zone_16N",GEOGCS["g",DATUM["d",SPHEROID["s",1,2]],PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],PROJECTION["Transverse_Mercator"],UNIT["Meter",1.0]]'
    assert unit_decision(utm)[:2] == (True, "projcs_metre_no_vertcs")
    assert unit_decision(utm + ',VERTCS["NAVD88",VDATUM["v"],UNIT["Meter",1.0]]')[:2] == (True, "vertcs_metre")
    mixed = utm.replace('UNIT["Meter",1.0]]', 'UNIT["Meter",1.0]],VERTCS["NAVD88",VDATUM["v"],UNIT["Foot_US",0.3048006096012192]]')
    assert unit_decision(mixed)[0] is False
    assert unit_decision('GEOGCS["g",UNIT["Degree",0.017]]')[0] is False
    spf = 'PROJCS["NAD_1983_StatePlane_Illinois_West_FIPS_1202_Feet",GEOGCS["GCS_North_American_1983",DATUM["D_North_American_1983",SPHEROID["GRS_1980",6378137.0,298.257222101]],PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],PROJECTION["Transverse_Mercator"],PARAMETER["False_Easting",2296583.333333333],UNIT["Foot_US",0.3048006096012192]],VERTCS["NAVD_1988",VDATUM["North_American_Vertical_Datum_1988"],PARAMETER["Vertical_Shift",0.0],PARAMETER["Direction",1.0],UNIT["Meter",1.0]]'
    assert unit_decision(spf)[:2] == (False, "vertcs_metre_projcs_foot_inconsistent")
    assert unit_decision(spf.replace('UNIT["Foot_US",0.3048006096012192]]', 'UNIT["Foot_International",0.3048]]'))[:2] == (False, "vertcs_metre_projcs_foot_inconsistent")
    assert regime_of([67.76, 1.5, 100.0, 108.82000000000001, 39.771999999997206]) == "lattice"
    assert regime_of([420.97008941667445, 370.79007166667725]) == "full"
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("candidates"); p.add_argument("--keys"); p.add_argument("--out")
    p = sp.add_parser("headers"); p.add_argument("--candidates"); p.add_argument("--probe-dir"); p.add_argument("--out")
    p = sp.add_parser("chunks"); p.add_argument("--headers"); p.add_argument("--probe-dir"); p.add_argument("--out")
    p = sp.add_parser("windows"); p.add_argument("--probed"); p.add_argument("--probe-dir"); p.add_argument("--out")
    p = sp.add_parser("refine"); p.add_argument("--probed"); p.add_argument("--probe-dir"); p.add_argument("--out")
    p = sp.add_parser("select"); p.add_argument("--probed"); p.add_argument("--out")
    p.add_argument("--regime", default="lattice"); p.add_argument("--per-project", type=int, default=2)
    p.add_argument("--max-bytes", type=int, default=1_000_000_000)
    p = sp.add_parser("validate"); p.add_argument("--sources"); p.add_argument("--key")
    p.add_argument("--shp"); p.add_argument("--shx"); p.add_argument("--prj")
    for name in ("build", "verify"):
        p = sp.add_parser(name)
        p.add_argument("--repo-root"); p.add_argument("--data-dir"); p.add_argument("--sources")
        p.add_argument("--regime", default="lattice")
        if name == "verify":
            p.add_argument("--expect-samples", type=int); p.add_argument("--expect-bytes", type=int)
    p = sp.add_parser("local-name"); p.add_argument("--key")
    sp.add_parser("selftest")
    a = ap.parse_args()
    {"candidates": cmd_candidates, "headers": cmd_headers, "chunks": cmd_chunks,
     "select": cmd_select, "windows": cmd_windows, "refine": cmd_refine, "validate": cmd_validate, "build": cmd_build,
     "verify": cmd_verify, "selftest": cmd_selftest,
     "local-name": lambda a: print(local_name(a.key))}[a.cmd](a)


if __name__ == "__main__":
    main()
