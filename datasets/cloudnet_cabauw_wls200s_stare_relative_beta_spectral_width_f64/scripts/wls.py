#!/usr/bin/env python3
"""Cloudnet Cabauw Vaisala WindCube WLS200S (serial 218) vertical-stare files.

Subcommands
  select      authoring-time: choose one stare file per slot date from cached
              per-date raw-files listings (prints sources.tsv)
  selftest    exercise the decoder on synthetic HDF5 files (positive and
              negative cases)
  check-meta  compare one /api/raw-files/<uuid> record with its pin
  check-file  validate one downloaded file (size, md5, full decode)
  build       emit raw little-endian float64 samples + index + stats
  verify      independently re-derive every sample and the index

Decoding uses the pure-stdlib HDF5 reader h5lite.py (copied unchanged from
datasets/cloudnet_juelich_target_classification_u8/scripts/).  The two primary
datasets (relative_beta, doppler_spectrum_width) are contiguous (layout class
1), unfiltered, little-endian IEEE-754 float64; their raw bytes are copied
verbatim.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import glob
import hashlib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
from h5lite import H5Error, H5File  # noqa: E402

DATASET_ID = "cloudnet_cabauw_wls200s_stare_relative_beta_spectral_width_f64"
INSTRUMENT_UUID = "dca88604-798e-4647-a44d-ec61ea412301"
INSTRUMENT_PID = "https://hdl.handle.net/21.12132/3.dca88604798e4647"
SERIAL = "218"
SITE = "cabauw"
MIN_SIZE = 5_000_000
NAME_RE = re.compile(r"WLS200s-218_(\d{4}-\d\d-\d\d)_(\d\d-\d\d-\d\d)_fixed_(\d+)_75m_200s\.nc")
SOURCES_HEADER = ["slot", "uuid", "filename", "size", "md5", "seq"]
# Files that passed size/MD5 but carry NaN rays (found by the download-time
# value check on 2026-12-23).  Their whole slot is skipped (no fall-through to
# a later file, so the rule stays "first file at or after 12:00 UTC").
#   2026-12-18 12:00:05: ray index 300 is NaN at all 194 gates in both
#   relative_beta and doppler_spectrum_width.
EXCLUDED_FILES = {
    "WLS200s-218_2026-12-18_12-00-05_fixed_120_75m_200s.nc": "ray 300 all-NaN in relative_beta and doppler_spectrum_width",
}
SOURCES_SHA256 = "aff20038133aaea3e115c9e22e08f20bbcb044e29151648ad8c8e97678b32631"
EXPECTED_ROWS = 170

GATES = 194
MIN_RAYS = 100
SERIES = {
    "relative_beta": "wls200s_stare_relative_beta_f64",
    "doppler_spectrum_width": "wls200s_stare_doppler_spectrum_width_f64",
}
# Degeneracy rules (same in build and verify).
RULES = {
    "relative_beta": {"min_distinct": 40, "max_mode_share": 0.50},
    "doppler_spectrum_width": {"min_distinct": 50, "max_mode_share": 0.80},
}
# relative_beta is stored rounded to 1e-9; values below 5e-10 underflow to an
# exact +0.0 (seen at low gates, up to ~0.9% of a file).  Zeros are kept as data,
# negatives (and -0.0) are fatal, and the zero share must stay below this cap.
MAX_BETA_ZERO_SHARE = 0.05
F64_PROPS = (0, 64, 52, 11, 0, 52, 1023)
# Calibration-epoch check.  relative_beta = K(settings) x f(range) x CNR_linear;
# the conversion factor at a gate is median over rays (beta > 0, finite cnr) of
# relative_beta / 10**(cnr/10).  K changed with instrument settings_id ten times
# between 2025-03 and 2026-06 (K at gate index 180 from 1.46e-5 to 1.98e-3); the
# recipe keeps only the current epoch (2026-07-03 on: K180 6.727e-5..6.734e-5,
# K100 5.681e-5..5.690e-5).  A file outside these bands is rejected.
K_BANDS = {180: (6.60e-5, 6.86e-5), 100: (5.58e-5, 5.80e-5)}
K_MIN_RAYS = 50  # rays with beta > 0 needed at a check gate  # offset, precision, exp loc/size, mant loc/size, bias


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


# ------------------------------------------------------------------ sources
def load_sources(path: Path, check_pin: bool = True) -> list[dict]:
    raw = path.read_bytes()
    if check_pin:
        got = hashlib.sha256(raw).hexdigest()
        if got != SOURCES_SHA256:
            fail(f"sources.tsv sha256 {got} != pinned {SOURCES_SHA256}")
    lines = raw.decode("ascii").splitlines()
    if lines[0].split("\t") != SOURCES_HEADER:
        fail("sources.tsv header mismatch")
    rows = []
    for line in lines[1:]:
        f = line.split("\t")
        if len(f) != len(SOURCES_HEADER):
            fail(f"bad sources.tsv line {line!r}")
        row = dict(zip(SOURCES_HEADER, f))
        m = NAME_RE.fullmatch(row["filename"])
        if not m or m.group(1) != row["slot"] or m.group(3) != row["seq"]:
            fail(f"sources.tsv row inconsistent: {line!r}")
        row["size"] = int(row["size"])
        rows.append(row)
    if len({r["filename"] for r in rows}) != len(rows):
        fail("duplicate filename in sources.tsv")
    if check_pin and len(rows) != EXPECTED_ROWS:
        fail(f"sources.tsv has {len(rows)} rows, expected {EXPECTED_ROWS}")
    return rows


def cmd_select(args) -> None:
    first = dt.date.fromisoformat(args.first)
    last = dt.date.fromisoformat(args.last)
    print("\t".join(SOURCES_HEADER))
    day = first
    picked = skipped = 0
    while day <= last:
        ds = day.isoformat()
        path = Path(args.cache) / f"raw_wls200s_cabauw_{ds}.json"
        records = json.loads(path.read_text())
        names = collections.Counter(r["filename"] for r in records)
        cands = []
        for r in records:
            m = NAME_RE.fullmatch(r["filename"])
            if not m or m.group(1) != ds or r["measurementDate"] != ds:
                continue
            if r["instrument"]["uuid"] != INSTRUMENT_UUID or r["instrument"]["serialNumber"] != SERIAL:
                continue
            if r["site"]["id"] != SITE or names[r["filename"]] != 1:
                continue
            if m.group(2) < "12-00-00":
                continue
            if int(r["size"]) < MIN_SIZE:
                print(f"{ds}: skipping short file {r['filename']} ({r['size']} B)", file=sys.stderr)
                continue
            cands.append((m.group(2), r, m.group(3)))
        if not cands:
            print(f"{ds}: no eligible fixed_*_75m_200s file at or after 12:00 UTC; slot skipped", file=sys.stderr)
            skipped += 1
        else:
            cands.sort(key=lambda c: c[0])
            _t, r, seq = cands[0]
            if r["filename"] in EXCLUDED_FILES:
                print(f"{ds}: first eligible file {r['filename']} is excluded "
                      f"({EXCLUDED_FILES[r['filename']]}); slot skipped", file=sys.stderr)
                skipped += 1
                day += dt.timedelta(days=args.step)
                continue
            print("\t".join([ds, r["uuid"], r["filename"], r["size"], r["checksum"], seq]))
            picked += 1
        day += dt.timedelta(days=args.step)
    print(f"selected {picked} slots, skipped {skipped}", file=sys.stderr)


def cmd_check_meta(args) -> None:
    rows = {r["filename"]: r for r in load_sources(Path(args.sources))}
    rec = json.loads(Path(args.meta).read_text())
    row = rows.get(rec.get("filename"))
    if row is None:
        fail(f"record filename {rec.get('filename')!r} not pinned")
    checks = [
        (rec["uuid"], row["uuid"], "uuid"),
        (rec["measurementDate"], row["slot"], "measurementDate"),
        (int(rec["size"]), row["size"], "size"),
        (rec["checksum"], row["md5"], "checksum"),
        (rec["site"]["id"], SITE, "site"),
        (rec["instrument"]["uuid"], INSTRUMENT_UUID, "instrument uuid"),
        (rec["instrument"]["pid"], INSTRUMENT_PID, "instrument pid"),
        (rec["instrument"]["serialNumber"], SERIAL, "serial"),
        (rec["instrument"]["instrumentId"], "wls200s", "instrumentId"),
    ]
    for got, want, what in checks:
        if got != want:
            fail(f"{row['filename']}: record {what} {got!r} != pinned {want!r}")


# ------------------------------------------------------------- decoding (A)
def _contiguous(f: H5File, addr: int, name: str) -> tuple[tuple[int, ...], int, int, bytes]:
    ds = f.dataset(addr)
    if ds["filters"]:
        fail(f"{name}: filter pipeline present {ds['filters']}")
    if ds["layout_class"] != 1:
        fail(f"{name}: layout class {ds['layout_class']} (want 1, contiguous)")
    lay = ds["layout_raw"]
    if len(lay) != 18:
        fail(f"{name}: unexpected contiguous layout message length {len(lay)}")
    data_addr, size = struct.unpack_from("<QQ", lay, 2)
    if data_addr == h5lite.UNDEF or data_addr + size > len(f.raw):
        fail(f"{name}: data extent outside file")
    return ds["shape"], data_addr, size, ds["datatype"]


def _is_f64le(datatype: bytes) -> bool:
    if len(datatype) < 20 or datatype[0] != 0x11:
        return False
    bits0, bits1, bits2 = datatype[1], datatype[2], datatype[3]
    size = struct.unpack_from("<I", datatype, 4)[0]
    props = struct.unpack_from("<HHBBBBI", datatype, 8)
    # bit0 byte order (0 = little), bits 1-3 padding 0, bits 4-5 mantissa norm 2 (implied 1), sign at bit 63
    return size == 8 and (bits0 & 0x01) == 0 and (bits0 & 0x0E) == 0 and ((bits0 >> 4) & 3) == 2 \
        and bits1 == 63 and bits2 == 0 and props == F64_PROPS


def _scalar_f64(f: H5File, addr: int, name: str) -> list[float]:
    shape, a, size, dtype = _contiguous(f, addr, name)
    if not _is_f64le(dtype):
        fail(f"{name}: not little-endian float64")
    n = 1
    for s in shape:
        n *= s
    if size != 8 * n:
        fail(f"{name}: size {size} != {8 * n}")
    return list(struct.unpack_from(f"<{n}d", f.raw, a))


def _scalar_i32(f: H5File, addr: int, name: str) -> list[int]:
    shape, a, size, dtype = _contiguous(f, addr, name)
    if dtype[0] != 0x10 or struct.unpack_from("<I", dtype, 4)[0] != 4 or dtype[1] & 0x01:
        fail(f"{name}: not little-endian 32-bit integer")
    n = 1
    for s in shape:
        n *= s
    if size != 4 * n:
        fail(f"{name}: size {size} != {4 * n}")
    return list(struct.unpack_from(f"<{n}i", f.raw, a))


def decode_file(raw: bytes, filename: str, seq: str) -> dict:
    """Build-side decoder (name index).  Returns header facts and the raw bytes of both arrays."""
    try:
        f = H5File(raw)
        root = f.links(f.root_addr, "name")
        sweeps = [k for k in root if k.startswith("Sweep_")]
        if len(sweeps) != 1:
            fail(f"{filename}: expected one Sweep_* group, found {sweeps}")
        attrs = f.attributes(f.root_addr)
        if attrs.get("instrument_name") != "WLS200s-218":
            fail(f"{filename}: instrument_name {attrs.get('instrument_name')!r}")
        if attrs.get("scan_id") != [int(seq)]:
            fail(f"{filename}: scan_id {attrs.get('scan_id')!r} != filename seq {seq}")
        scan_file_name = attrs.get("scan_file_name")
        if not isinstance(scan_file_name, str) or not scan_file_name.upper().startswith("STARE_75M"):
            fail(f"{filename}: scan_file_name {scan_file_name!r} is not a 75 m stare")
        gaddr = root[sweeps[0]]
        gattrs = f.attributes(gaddr)
        if gattrs.get("res_file_name") != "75m_200s":
            fail(f"{filename}: res_file_name {gattrs.get('res_file_name')!r}")
        g = f.links(gaddr, "name")
        for need in ("relative_beta", "doppler_spectrum_width", "cnr", "range", "elevation",
                     "range_gate_length", "ray_accumulation_time"):
            if need not in g:
                fail(f"{filename}: dataset {need} missing")
        rng = _scalar_i32(f, g["range"], "range")
        if len(rng) != GATES:
            fail(f"{filename}: {len(rng)} range gates, expected {GATES}")
        if any(b <= a for a, b in zip(rng, rng[1:])) or rng[0] <= 0:
            fail(f"{filename}: range not strictly increasing")
        rgl = _scalar_f64(f, g["range_gate_length"], "range_gate_length")
        if rgl != [75.0]:
            fail(f"{filename}: range_gate_length {rgl}")
        acc = _scalar_i32(f, g["ray_accumulation_time"], "ray_accumulation_time")
        if acc != [1000]:
            fail(f"{filename}: ray_accumulation_time {acc}")
        elev = _scalar_f64(f, g["elevation"], "elevation")
        if not elev or any(not (89.5 <= e <= 90.5) for e in elev):
            fail(f"{filename}: non-vertical ray elevation")
        out = {"rays": len(elev), "gates": GATES, "scan_file_name": scan_file_name,
               "sweep_group": sweeps[0], "range_first_last": [rng[0], rng[-1]], "arrays": {}}
        for var in SERIES:
            shape, a, size, dtype = _contiguous(f, g[var], var)
            if not _is_f64le(dtype):
                fail(f"{filename}: {var} is not little-endian IEEE float64")
            if len(shape) != 2 or shape[1] != GATES or shape[0] != len(elev):
                fail(f"{filename}: {var} shape {shape} (rays {len(elev)}, gates {GATES})")
            if shape[0] < MIN_RAYS:
                fail(f"{filename}: only {shape[0]} rays")
            if size != shape[0] * shape[1] * 8:
                fail(f"{filename}: {var} size {size} != {shape[0] * shape[1] * 8}")
            out["arrays"][var] = raw[a:a + size]
        # cnr: read only for the calibration-epoch check, never emitted
        shape, a, size, dtype = _contiguous(f, g["cnr"], "cnr")
        if not _is_f64le(dtype):
            fail(f"{filename}: cnr is not little-endian IEEE float64")
        if tuple(shape) != (len(elev), GATES) or size != len(elev) * GATES * 8:
            fail(f"{filename}: cnr shape {shape} != relative_beta shape ({len(elev)}, {GATES})")
        out["k"] = calibration_k(_host_doubles(out["arrays"]["relative_beta"]),
                                 _host_doubles(raw[a:a + size]), len(elev), filename)
        return out
    except H5Error as exc:
        fail(f"{filename}: HDF5 structure error: {exc}")


def calibration_k(beta, cnr, rays: int, filename: str) -> dict:
    """Build-side K check: median of beta / 10**(cnr/10) over rays at each check gate."""
    ks = {}
    for gate, (lo, hi) in K_BANDS.items():
        rat = sorted(beta[r * GATES + gate] / 10.0 ** (cnr[r * GATES + gate] / 10.0)
                     for r in range(rays) if beta[r * GATES + gate] > 0.0 and math.isfinite(cnr[r * GATES + gate]))
        if len(rat) < K_MIN_RAYS:
            fail(f"{filename}: only {len(rat)} rays with beta > 0 at gate {gate}; cannot establish calibration epoch")
        m = len(rat) // 2
        k = rat[m] if len(rat) % 2 else (rat[m - 1] + rat[m]) / 2.0
        if not (lo <= k <= hi):
            fail(f"{filename}: calibration factor K{gate} = {k:.4e} outside the current-epoch band "
                 f"[{lo:.3e}, {hi:.3e}] (different relative_beta calibration regime)")
        ks[f"k{gate}"] = k
    return ks


def _host_doubles(b: bytes) -> array.array:
    arr = array.array("d")
    arr.frombytes(b)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr


def value_checks(var: str, vals, filename: str) -> dict:
    """Build-side value checks and statistics on the stored float64 values."""
    nonfinite = sum(1 for x in vals if not math.isfinite(x))
    if nonfinite:
        fail(f"{filename}: {var} has {nonfinite} NaN/inf values (fill policy: none allowed)")
    if var == "relative_beta":
        bad = [x for x in vals if math.copysign(1.0, x) < 0.0 or float(f"{x:.9f}") != x]
        if bad:
            fail(f"{filename}: relative_beta has {len(bad)} values < 0 (or -0.0) or off the 1e-9 decimal lattice, e.g. {bad[:3]}")
        zeros = sum(1 for x in vals if x == 0.0)
        if zeros >= MAX_BETA_ZERO_SHARE * len(vals):
            fail(f"{filename}: relative_beta zero share {zeros / len(vals):.4f} >= {MAX_BETA_ZERO_SHARE}")
    else:
        bad = [x for x in vals if not (0.0 < x <= 10.0) or float(f"{x:.2f}") != x]
        if bad:
            fail(f"{filename}: doppler_spectrum_width has {len(bad)} values outside (0,10] or off the 0.01 lattice, e.g. {bad[:3]}")
    c = collections.Counter(vals)
    mode_val, mode_n = c.most_common(1)[0]
    st = {"min": min(vals), "max": max(vals), "distinct": len(c),
          "mode_value": mode_val, "mode_share": mode_n / len(vals), "nan_count": 0}
    rule = RULES[var]
    if st["min"] == st["max"]:
        fail(f"{filename}: {var} constant")
    if st["distinct"] < rule["min_distinct"]:
        fail(f"{filename}: {var} only {st['distinct']} distinct values")
    if st["mode_share"] >= rule["max_mode_share"]:
        fail(f"{filename}: {var} mode share {st['mode_share']:.3f}")
    return st


def check_file(path: Path, row: dict) -> dict:
    raw = path.read_bytes()
    if len(raw) != row["size"]:
        fail(f"{row['filename']}: size {len(raw)} != pinned {row['size']}")
    if hashlib.md5(raw).hexdigest() != row["md5"]:
        fail(f"{row['filename']}: md5 mismatch")
    info = decode_file(raw, row["filename"], row["seq"])
    info["stats"] = {var: value_checks(var, _host_doubles(b), row["filename"]) for var, b in info["arrays"].items()}
    return info


def cmd_check_file(args) -> None:
    rows = {r["filename"]: r for r in load_sources(Path(args.sources))}
    row = rows.get(args.filename) or fail(f"{args.filename} not pinned")
    info = check_file(Path(args.file), row)
    print(f"  ok {args.filename}: {info['rays']} rays x {info['gates']} gates, "
          f"K180 {info['k']['k180']:.4e} K100 {info['k']['k100']:.4e}, "
          f"beta distinct {info['stats']['relative_beta']['distinct']}, "
          f"width distinct {info['stats']['doppler_spectrum_width']['distinct']}")


# ------------------------------------------------------------------- build
def sample_rel(series_id: str, filename: str) -> str:
    return f"samples/{DATASET_ID}/{series_id}/{filename[:-3]}.f64"


def read_manifest_series(path: Path) -> dict:
    import tomllib
    m = tomllib.loads(path.read_text())
    return {s["id"]: s for s in m["series"]}


def cmd_build(args) -> None:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads) / "nc"
    root = Path(args.data_root)
    for sid in SERIES.values():
        d = root / "samples" / DATASET_ID / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.f64"):
            old.unlink()
    index_rows = []
    seen = {sid: {} for sid in SERIES.values()}
    stats_out = {"files": [], "scan_file_names": collections.Counter(), "seq": collections.Counter()}
    for row in sorted(rows, key=lambda r: r["slot"]):
        info = check_file(downloads / row["filename"], row)
        stats_out["scan_file_names"][info["scan_file_name"]] += 1
        stats_out["seq"][row["seq"]] += 1
        stats_out["files"].append({"slot": row["slot"], "filename": row["filename"], "rays": info["rays"],
                                   "sweep_group": info["sweep_group"], "range_first_last": info["range_first_last"],
                                   "k180": info["k"]["k180"], "k100": info["k"]["k100"]})
        for var, b in info["arrays"].items():
            sid = SERIES[var]
            digest = hashlib.sha256(b).hexdigest()
            if digest in seen[sid]:
                fail(f"{row['filename']}: {sid} identical to {seen[sid][digest]}")
            seen[sid][digest] = row["filename"]
            rel = sample_rel(sid, row["filename"])
            (root / rel).write_bytes(b)
            st = info["stats"][var]
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(b),
                "value_count": len(b) // 8, "shape": [info["rays"], GATES], "axes": ["ray", "range_gate"],
                "source_file": row["filename"], "source_uuid": row["uuid"], "source_md5": row["md5"],
                "source_variable": f"{info['sweep_group']}/{var}", "slot_date": row["slot"], "scan_id": int(row["seq"]),
                "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
                "mode_value": st["mode_value"], "mode_share": round(st["mode_share"], 6),
                "nan_count": 0, "sha256": digest,
                "calibration_k180": info["k"]["k180"], "calibration_k100": info["k"]["k100"],
            })
        print(f"  {row['slot']} {row['filename']} rays={info['rays']} K180={info['k']['k180']:.4e}")
    idx = root / "index" / DATASET_ID
    idx.mkdir(parents=True, exist_ok=True)
    with open(idx / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    filt = root / "filtered" / DATASET_ID
    filt.mkdir(parents=True, exist_ok=True)
    totals = collections.defaultdict(lambda: [0, 0])
    for r in index_rows:
        totals[r["series_id"]][0] += 1
        totals[r["series_id"]][1] += r["sample_size_bytes"]
    stats_out["totals"] = {k: {"sample_count": v[0], "total_size_bytes": v[1]} for k, v in totals.items()}
    stats_out["scan_file_names"] = dict(stats_out["scan_file_names"])
    stats_out["seq"] = dict(stats_out["seq"])
    k180 = [x["k180"] for x in stats_out["files"]]
    stats_out["calibration_k180_range"] = [min(k180), max(k180)]
    (filt / "ingest_stats.json").write_text(json.dumps(stats_out, indent=1, sort_keys=True))
    print(json.dumps(stats_out["totals"], indent=1))
    check_manifest_totals(Path(args.manifest), stats_out["totals"])


def check_manifest_totals(manifest: Path, totals: dict) -> None:
    series = read_manifest_series(manifest)
    for sid, t in totals.items():
        s = series.get(sid) or fail(f"manifest lacks series {sid}")
        if s.get("sample_count") != t["sample_count"] or s.get("total_size_bytes") != t["total_size_bytes"]:
            fail(f"manifest {sid}: sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
                 f"!= realized {t['sample_count']}/{t['total_size_bytes']}")
    if set(series) != set(totals):
        fail(f"manifest series {sorted(series)} != realized {sorted(totals)}")


# ------------------------------------------------------------ decoding (B)
def _layout_from_messages(f: H5File, addr: int, name: str) -> tuple[tuple[int, ...], int, int]:
    """Verify-side: read dataspace, datatype, filters and layout straight from the message list."""
    shape = None
    layout = None
    dtype = None
    for mtype, _flags, payload in f.messages(addr):
        if mtype == h5lite.MSG_FILTERS:
            fail(f"{name}: filter pipeline present")
        elif mtype == h5lite.MSG_DATASPACE:
            shape = h5lite.decode_dataspace(payload)
        elif mtype == h5lite.MSG_DATATYPE:
            dtype = payload
        elif mtype == h5lite.MSG_LAYOUT:
            layout = payload
    if shape is None or layout is None or dtype is None:
        fail(f"{name}: missing dataspace/datatype/layout message")
    if layout[0] != 3 or layout[1] != 1:
        fail(f"{name}: layout version/class {layout[0]}/{layout[1]} (want 3/1)")
    if dtype[0] & 0x0F != 1 or dtype[0] >> 4 != 1 or dtype[1] & 1 or struct.unpack_from("<I", dtype, 4)[0] != 8 \
            or struct.unpack_from("<HHBBBBI", dtype, 8) != F64_PROPS:
        fail(f"{name}: datatype is not LE IEEE float64")
    data_addr = int.from_bytes(layout[2:10], "little")
    size = int.from_bytes(layout[10:18], "little")
    return shape, data_addr, size


def decode_file_b(raw: bytes, filename: str) -> dict:
    """Verify-side decoder: links via the creation-order index, own message walk, struct unpack."""
    try:
        f = H5File(raw)
        root = f.links(f.root_addr, "creation_order")
        sweeps = sorted(k for k in root if re.fullmatch(r"Sweep_\d+-\d+", k))
        if len(sweeps) != 1:
            fail(f"{filename}: sweep groups {sweeps}")
        g = f.links(root[sweeps[0]], "creation_order")
        out = {}
        for var in SERIES:
            shape, a, size = _layout_from_messages(f, g[var], var)
            if len(shape) != 2 or shape[1] != GATES or size != shape[0] * GATES * 8 or a + size > len(raw):
                fail(f"{filename}: {var} shape/extent {shape} {a} {size}")
            n = shape[0] * GATES
            vals = struct.unpack_from(f"<{n}d", raw, a)
            out[var] = (shape, vals, struct.pack(f"<{n}d", *vals))
        shape, a, size = _layout_from_messages(f, g["cnr"], "cnr")
        bshape = out["relative_beta"][0]
        if tuple(shape) != tuple(bshape) or size != bshape[0] * GATES * 8 or a + size > len(raw):
            fail(f"{filename}: cnr shape/extent {shape} {a} {size}")
        out["k"] = calibration_k_b(out["relative_beta"][1], struct.unpack_from(f"<{bshape[0] * GATES}d", raw, a),
                                   bshape[0], filename)
        return out
    except H5Error as exc:
        fail(f"{filename}: HDF5 structure error (verify): {exc}")


def calibration_k_b(beta, cnr, rays: int, filename: str) -> dict:
    """Verify-side K check (statistics.median, math.pow), same bands as build."""
    import statistics
    ks = {}
    for gate in sorted(K_BANDS):
        col = [(beta[gate + GATES * r], cnr[gate + GATES * r]) for r in range(rays)]
        rat = [b / math.pow(10.0, c / 10.0) for b, c in col if b > 0.0 and not math.isnan(c) and abs(c) != math.inf]
        if len(rat) < K_MIN_RAYS:
            fail(f"{filename}: verify: {len(rat)} rays with beta > 0 at gate {gate}")
        k = statistics.median(rat)
        lo, hi = K_BANDS[gate]
        if k < lo or k > hi:
            fail(f"{filename}: verify: K{gate} = {k:.4e} outside [{lo:.3e}, {hi:.3e}]")
        ks[gate] = k
    return ks


def value_checks_b(var: str, vals, filename: str) -> dict:
    """Verify-side checks: integer-quantum test instead of string formatting."""
    if any(x != x or x in (math.inf, -math.inf) for x in vals):
        fail(f"{filename}: {var} contains NaN/inf")
    q = 1e9 if var == "relative_beta" else 100.0
    for x in vals:
        if var == "relative_beta" and not (x >= 0.0 and math.copysign(1.0, x) > 0.0):
            fail(f"{filename}: relative_beta value {x} < 0 or -0.0")
        if var != "relative_beta" and not (0.0 < x <= 10.0):
            fail(f"{filename}: doppler_spectrum_width value {x} out of (0,10]")
        if round(x * q) / q != x:
            fail(f"{filename}: {var} value {x!r} off the 1/{q:g} lattice")
    counts: dict = {}
    for x in vals:
        counts[x] = counts.get(x, 0) + 1
    if var == "relative_beta" and counts.get(0.0, 0) >= MAX_BETA_ZERO_SHARE * len(vals):
        fail(f"{filename}: relative_beta zero share {counts.get(0.0, 0) / len(vals):.4f} too high")
    mode_val = max(counts, key=lambda k: (counts[k], -k))
    mode_n = counts[mode_val]
    srt = sorted(counts)
    st = {"min": srt[0], "max": srt[-1], "distinct": len(srt), "mode_share": mode_n / len(vals)}
    rule = RULES[var]
    if st["min"] == st["max"] or st["distinct"] < rule["min_distinct"] or st["mode_share"] >= rule["max_mode_share"]:
        fail(f"{filename}: {var} degenerate {st}")
    return st


def cmd_verify(args) -> None:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads) / "nc"
    root = Path(args.data_root)
    idx_rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_path = {r["sample_path"]: r for r in idx_rows}
    if len(by_path) != len(idx_rows) or len(idx_rows) != 2 * len(rows):
        fail(f"index has {len(idx_rows)} rows for {len(rows)} files")
    totals = collections.defaultdict(lambda: {"sample_count": 0, "total_size_bytes": 0})
    digests = {sid: set() for sid in SERIES.values()}
    expected_files = set()
    for row in rows:
        raw = (downloads / row["filename"]).read_bytes()
        if len(raw) != row["size"] or hashlib.md5(raw).hexdigest() != row["md5"]:
            fail(f"{row['filename']}: size/md5 mismatch")
        dec = decode_file_b(raw, row["filename"])
        ks = dec.pop("k")
        for var, (shape, vals, packed) in dec.items():
            sid = SERIES[var]
            rel = sample_rel(sid, row["filename"])
            expected_files.add(rel)
            sample = (root / rel).read_bytes()
            if sample != packed:
                fail(f"{rel}: sample bytes differ from independent re-decode")
            st = value_checks_b(var, struct.unpack(f"<{len(sample) // 8}d", sample), row["filename"])
            ir = by_path.get(rel) or fail(f"{rel}: missing from index")
            want = {"dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "float", "bit_width": 64,
                    "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                    "sample_size_bytes": len(sample), "value_count": len(sample) // 8,
                    "shape": [shape[0], GATES], "source_file": row["filename"], "source_md5": row["md5"],
                    "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
                    "mode_share": round(st["mode_share"], 6), "nan_count": 0,
                    "sha256": hashlib.sha256(sample).hexdigest()}
            for k, v in want.items():
                if ir.get(k) != v:
                    fail(f"{rel}: index field {k} = {ir.get(k)!r}, expected {v!r}")
            for gate, k in ks.items():
                got = ir.get(f"calibration_k{gate}")
                if not isinstance(got, float) or abs(got - k) > 1e-9 * k:
                    fail(f"{rel}: index calibration_k{gate} = {got!r}, verify recomputed {k!r}")
            if ir["sha256"] in digests[sid]:
                fail(f"{rel}: duplicate sample")
            digests[sid].add(ir["sha256"])
            totals[sid]["sample_count"] += 1
            totals[sid]["total_size_bytes"] += len(sample)
    on_disk = {str(p.relative_to(root)) for sid in SERIES.values()
               for p in (root / "samples" / DATASET_ID / sid).glob("*")}
    if on_disk != expected_files:
        fail(f"sample directory mismatch: extra {sorted(on_disk - expected_files)[:3]} missing {sorted(expected_files - on_disk)[:3]}")
    check_manifest_totals(Path(args.manifest), dict(totals))
    print(f"verified {len(idx_rows)} samples: {json.dumps(dict(totals))}")


# ---------------------------------------------------------------- selftest
def _synthetic_h5(rays: int, beta: list[float], width: list[float], *, gates: int = GATES, seq: int = 99,
                  res: str = "75m_200s", elev: float = 90.0, acc: int = 1000, filt: bool = False,
                  layout_class: int = 1, big_endian: bool = False, k_scale: float = 1.0,
                  with_cnr: bool = True) -> bytes:
    """Write a minimal superblock-v2 HDF5 file with the structure decode_file expects.

    Compact links and compact attributes only (no fractal heaps, no Link Info
    message), so the verify decoder's creation-order index path is exercised
    only on real files; on synthetic files both decoders see the compact links.
    The filter / layout / byte-order faults apply to the two primary arrays.
    """
    buf = bytearray(b"\x00" * 48)
    objects: list[tuple[int, bytes]] = []

    def alloc(data: bytes) -> int:
        pos = len(buf)
        buf.extend(data)
        return pos

    def ohdr(msgs: list[tuple[int, bytes]]) -> int:
        body = bytearray()
        for mtype, payload in msgs:
            body += struct.pack("<BHB", mtype, len(payload), 0) + payload
        head = b"OHDR" + bytes([2, 0x02]) + struct.pack("<I", len(body))  # flags: 4-byte chunk size
        block = head + bytes(body)
        return alloc(block + struct.pack("<I", h5lite.lookup3(block)))

    def dtype_f64(primary: bool = False) -> bytes:
        b0 = 0x20 | (1 if big_endian and primary else 0)
        return bytes([0x11, b0, 63, 0]) + struct.pack("<I", 8) + struct.pack("<HHBBBBI", *F64_PROPS)

    def dtype_i32() -> bytes:
        return bytes([0x10, 0x08, 0, 0]) + struct.pack("<I", 4) + struct.pack("<HH", 0, 32)

    def dataspace(shape) -> bytes:
        return bytes([2, len(shape), 0, 1 if shape else 0]) + b"".join(struct.pack("<Q", s) for s in shape)

    def dataset(shape, dtype: bytes, data: bytes, primary: bool = False) -> int:
        a = alloc(data)
        if layout_class == 1 or not primary:
            lay = bytes([3, 1]) + struct.pack("<QQ", a, len(data))
        else:
            lay = bytes([3, 2, 3]) + struct.pack("<Q3I", h5lite.UNDEF, 10, GATES, 8)  # chunked
        msgs = [(1, dataspace(shape)), (3, dtype), (8, lay)]
        if filt and primary:
            msgs.append((0x0B, bytes([2, 1]) + struct.pack("<HHH", 1, 0, 1) + struct.pack("<I", 4)))
        return ohdr(msgs)

    def link(name: str, addr: int) -> bytes:
        nb = name.encode()
        return bytes([1, 0]) + bytes([len(nb)]) + nb + struct.pack("<Q", addr)

    def attr_str(name: str, value: str) -> bytes:
        nb = name.encode() + b"\x00"
        vb = value.encode()
        dt_ = bytes([0x13, 0, 0, 0]) + struct.pack("<I", len(vb))
        ds_ = bytes([2, 0, 0, 0])
        return bytes([3, 0]) + struct.pack("<HHH", len(nb), len(dt_), len(ds_)) + b"\x00" + nb + dt_ + ds_ + vb

    def attr_i32(name: str, value: int) -> bytes:
        nb = name.encode() + b"\x00"
        dt_ = dtype_i32()
        ds_ = bytes([2, 1, 0, 1]) + struct.pack("<Q", 1)
        return bytes([3, 0]) + struct.pack("<HHH", len(nb), len(dt_), len(ds_)) + b"\x00" + nb + dt_ + ds_ + struct.pack("<i", value)

    pack_d = lambda vals, primary=False: (struct.pack(f">{len(vals)}d", *vals) if big_endian and primary
                                          else struct.pack(f"<{len(vals)}d", *vals))
    rng = [150, 200] + [150 + 75 * k for k in range(2, gates)]
    # cnr consistent with a per-gate K (current epoch at the check gates);
    # k_scale moves the file into another calibration regime
    kgate = {180: 6.73e-5, 100: 5.685e-5}
    cnr = []
    for i, b in enumerate(beta):
        kk = kgate.get(i % gates, 6.0e-5) * k_scale
        cnr.append(round(10.0 * math.log10(b / kk), 2) if b > 0 else -30.0)
    kids = {
        "relative_beta": dataset((rays, gates), dtype_f64(True), pack_d(beta, True), True),
        "doppler_spectrum_width": dataset((rays, gates), dtype_f64(True), pack_d(width, True), True),
        "range": dataset((gates,), dtype_i32(), struct.pack(f"<{gates}i", *rng)),
        "elevation": dataset((rays,), dtype_f64(), pack_d([elev] * rays)),
        "range_gate_length": dataset((), dtype_f64(), pack_d([75.0])),
        "ray_accumulation_time": dataset((), dtype_i32(), struct.pack("<i", acc)),
    }
    if with_cnr:
        kids["cnr"] = dataset((rays, gates), dtype_f64(), pack_d(cnr))
    grp = ohdr([(6, link(k, v)) for k, v in kids.items()] + [(0x0C, attr_str("res_file_name", res))])
    root = ohdr([(6, link("Sweep_123-1", grp)),
                 (0x0C, attr_str("instrument_name", "WLS200s-218")),
                 (0x0C, attr_i32("scan_id", seq)),
                 (0x0C, attr_str("scan_file_name", "STARE_75m_1000ms_150m_including_200m_10min"))])
    sb = b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<4Q", 0, h5lite.UNDEF, len(buf), root)
    buf[0:44] = sb
    buf[44:48] = struct.pack("<I", h5lite.lookup3(bytes(sb)))
    return bytes(buf)


def run_selftest() -> None:
    import random
    rnd = random.Random(7)
    rays = 120
    n = rays * GATES
    beta = [rnd.choice([rnd.randint(4, 200), rnd.randint(1000, 1_000_000)]) / 1e9 for _ in range(n)]
    for i in range(0, n, 997):  # lattice-underflow zeros are valid data (~0.1%)
        beta[i] = 0.0
    width = [rnd.choice([16, 292, rnd.randint(16, 292)]) / 100 for _ in range(n)]

    def run(raw: bytes, seq: str = "99") -> dict:
        info = decode_file(raw, "synthetic.nc", seq)
        info["stats"] = {v: value_checks(v, _host_doubles(b), "synthetic.nc") for v, b in info["arrays"].items()}
        return info

    good = _synthetic_h5(rays, beta, width)
    info = run(good)
    assert info["rays"] == rays
    assert abs(info["k"]["k180"] / 6.73e-5 - 1) < 3e-3 and abs(info["k"]["k100"] / 5.685e-5 - 1) < 3e-3, info["k"]
    assert info["arrays"]["relative_beta"] == struct.pack(f"<{n}d", *beta)
    assert info["arrays"]["doppler_spectrum_width"] == struct.pack(f"<{n}d", *width)
    dec_b = decode_file_b(good, "synthetic.nc")  # compact links: creation order == link message order
    assert dec_b["relative_beta"][2] == info["arrays"]["relative_beta"]
    assert dec_b["doppler_spectrum_width"][2] == info["arrays"]["doppler_spectrum_width"]
    assert all(abs(dec_b["k"][g] - info["k"][f"k{g}"]) <= 1e-9 * info["k"][f"k{g}"] for g in K_BANDS)
    for var, vals in (("relative_beta", beta), ("doppler_spectrum_width", width)):
        st_a = info["stats"][var]
        st_b = value_checks_b(var, vals, "synthetic.nc")
        assert (st_a["min"], st_a["max"], st_a["distinct"]) == (st_b["min"], st_b["max"], st_b["distinct"])
        assert abs(st_a["mode_share"] - st_b["mode_share"]) < 1e-12
    negatives = {
        "wrong gates": lambda: _synthetic_h5(rays, beta[:rays * 193], width[:rays * 193], gates=193),
        "wrong res": lambda: _synthetic_h5(rays, beta, width, res="100m_200s"),
        "wrong seq": lambda: _synthetic_h5(rays, beta, width, seq=83),
        "elevation": lambda: _synthetic_h5(rays, beta, width, elev=75.0),
        "accumulation": lambda: _synthetic_h5(rays, beta, width, acc=500),
        "filtered": lambda: _synthetic_h5(rays, beta, width, filt=True),
        "chunked layout": lambda: _synthetic_h5(rays, beta, width, layout_class=2),
        "big endian": lambda: _synthetic_h5(rays, beta, width, big_endian=True),
        "nan beta": lambda: _synthetic_h5(rays, [math.nan] + beta[1:], width),
        "negative beta": lambda: _synthetic_h5(rays, [-1e-9] + beta[1:], width),
        "negative zero beta": lambda: _synthetic_h5(rays, [-0.0] + beta[1:], width),
        "zero-heavy beta": lambda: _synthetic_h5(rays, [0.0] * (n // 10) + beta[n // 10:], width),
        "off-lattice beta": lambda: _synthetic_h5(rays, [1.5e-10] + beta[1:], width),
        "off-lattice width": lambda: _synthetic_h5(rays, beta, [0.165] + width[1:]),
        "constant width": lambda: _synthetic_h5(rays, beta, [0.16] * n),
        "few rays": lambda: _synthetic_h5(50, beta[:50 * GATES], width[:50 * GATES]),
        "K above epoch band": lambda: _synthetic_h5(rays, beta, width, k_scale=29.4),
        "K below epoch band": lambda: _synthetic_h5(rays, beta, width, k_scale=0.217),
        "K just outside band": lambda: _synthetic_h5(rays, beta, width, k_scale=1.03),
        "cnr missing": lambda: _synthetic_h5(rays, beta, width, with_cnr=False),
    }
    for label, make in negatives.items():
        try:
            run(make())
        except SystemExit as exc:
            if not str(exc).startswith("FATAL"):
                raise
            continue
        raise AssertionError(f"selftest negative case accepted: {label}")
    # verify-side quantum test must reject what build rejects
    for bad in ([1.5e-10] + beta[1:], [-1e-9] + beta[1:], [-0.0] + beta[1:], [0.0] * (n // 10) + beta[n // 10:]):
        try:
            value_checks_b("relative_beta", bad, "x")
        except SystemExit:
            pass
        else:
            raise AssertionError("verify lattice check accepted off-lattice beta")
    # verify-side K check must reject an out-of-epoch file too
    for ks_ in (29.4, 0.217, 1.03):
        try:
            decode_file_b(_synthetic_h5(rays, beta, width, k_scale=ks_), "x")
        except SystemExit:
            pass
        else:
            raise AssertionError(f"verify K check accepted k_scale {ks_}")
    # corrupt a checksum byte: HDF5 metadata checksums must catch it
    corrupt = bytearray(good)
    root_addr = struct.unpack_from("<Q", good, 36)[0]
    corrupt[root_addr + 14] ^= 0xFF  # inside the root group's object header chunk
    try:
        run(bytes(corrupt))
    except SystemExit:
        pass
    else:
        raise AssertionError("corrupted object header accepted")
    print(f"selftest ok: 1 positive, {len(negatives) + 8} negative cases")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("select")
    p.add_argument("--cache", required=True)
    p.add_argument("--first", required=True)
    p.add_argument("--last", required=True)
    p.add_argument("--step", type=int, required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-meta")
    p.add_argument("--sources", required=True)
    p.add_argument("--meta", required=True)
    p = sub.add_parser("check-file")
    p.add_argument("--sources", required=True)
    p.add_argument("--filename", required=True)
    p.add_argument("--file", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"select": cmd_select, "selftest": lambda a: run_selftest(), "check-meta": cmd_check_meta,
     "check-file": cmd_check_file, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
