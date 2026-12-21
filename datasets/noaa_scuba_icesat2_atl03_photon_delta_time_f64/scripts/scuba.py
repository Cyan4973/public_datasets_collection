#!/usr/bin/env python3
"""Validate, build and verify the SCuBA ICESat-2 ATL03 photon delta_time (f64) recipe.

Pure standard library. No network: download.sh fetches with curl.

Each download file <sample_id>.span is the exact byte range
[local_header_offset, data_offset + compressed_size) of one .las member of a
pinned SCuBA regional zip: the ZIP local file header, the member name, the
local extra field, then the raw-deflate member data.

Subcommands:
  validate  check every span (local header, inflate, size, CRC32, LAS 1.4 PDRF 6
            rl 50 layout, time sanity,
            SCuBA class-41/class-40 block structure) and write download_inventory.tsv
  build     inflate each span, copy record bytes 22..29 (GPS time = ATL03
            delta_time) of every point into one raw LE float64 sample per member
  verify    independent re-derivation with struct.iter_unpack, byte comparison,
            index, sha256, stored-dtype min/max, signature checks, manifest totals
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib
import zlib
from array import array

DATASET_ID = "noaa_scuba_icesat2_atl03_photon_delta_time_f64"
SERIES_ID = "atl03_photon_delta_time_f64"
RECORD_LEN = 50
PDRF = 6
GPS_OFF = 22
CLASS_OFF = 16            # PDRF 6 classification byte
CLASS_SURFACE = 41        # ASPRS 41: sea/water surface (SCuBA writer)
CLASS_BATHY = 40          # ASPRS 40: bathymetric point
MIN_POINTS = 1000
ATLAS_EPOCH = datetime.datetime(2018, 1, 1, tzinfo=datetime.timezone.utc)
# ATL03 delta_time of releases covering 2019-01-01 .. 2024-12-31 (seconds since 2018-01-01).
EPOCH_WINDOW = (3.10e7, 2.25e8)
PULSE = 1.0e-4            # ATLAS 10 kHz pulse period, nominal
LATTICE_MAX_STEP = 0.01   # lattice check applies to positive steps up to 100 pulses
LATTICE_TOL = 0.05        # |step/PULSE - round(step/PULSE)| tolerance (fraction of a pulse)
LATTICE_MIN_FRACTION = 0.999
MIN_REPEAT_FRACTION = 0.02  # same-pulse multi-photon repeats must be present
FLOOR_VALUES = 10000
FLOOR_MEDIAN = 1000
CAP_BYTES = 1_000_000_000
NAME_RE = re.compile(r"SCUBA_(gt[123][lr])_ATL03_(\d{14})_(\d{8})_(006)_(\d{2})\.las$")


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


def read_sources(path):
    rows = []
    with open(path) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        for line in f:
            if not line.strip():
                continue
            r = dict(zip(hdr, line.rstrip("\n").split("\t")))
            for k in ("zip_size", "local_header_offset", "data_offset", "compressed_size",
                      "uncompressed_size"):
                r[k] = int(r[k])
            r["crc32"] = int(r["crc32"], 16)
            m = NAME_RE.search(r["member_name"])
            if not m:
                die(f"member name pattern mismatch: {r['member_name']}")
            sid = f"ATL03_{m.group(2)}_{m.group(3)}_{m.group(4)}_{m.group(5)}_{m.group(1)}"
            if sid != r["sample_id"]:
                die(f"sample_id mismatch {sid} != {r['sample_id']}")
            r["granule_start"] = datetime.datetime.strptime(m.group(2), "%Y%m%d%H%M%S").replace(
                tzinfo=datetime.timezone.utc)
            rows.append(r)
    ids = [r["sample_id"] for r in rows]
    if len(set(ids)) != len(ids):
        die("duplicate sample_id in sources.tsv")
    keys = [(r["sample_id"][:-9], r["sample_id"][-4:]) for r in rows]  # granule w/o version, beam
    if len(set(keys)) != len(keys):
        die("duplicate granule-beam in sources.tsv")
    return rows


def span_path(dl, r):
    return os.path.join(dl, "spans", r["sample_id"] + ".span")


def inflate_member(dl, r):
    """Return (las_bytes, span_sha256) after local-header, size and CRC checks."""
    p = span_path(dl, r)
    with open(p, "rb") as f:
        span = f.read()
    exp = r["data_offset"] + r["compressed_size"] - r["local_header_offset"]
    if len(span) != exp:
        die(f"{r['sample_id']}: span size {len(span)} != {exp}")
    sig, _, flag, meth, _, _, _, _, _, nl, el = struct.unpack("<IHHHHHIIIHH", span[:30])
    if sig != 0x04034B50:
        die(f"{r['sample_id']}: bad local header signature")
    if meth not in (0, 8):
        die(f"{r['sample_id']}: unsupported method {meth}")
    if 30 + nl + el != r["data_offset"] - r["local_header_offset"]:
        die(f"{r['sample_id']}: local header length mismatch")
    if span[30:30 + nl].decode("utf-8") != r["member_name"]:
        die(f"{r['sample_id']}: local header name mismatch")
    data = span[30 + nl + el:]
    if meth == 8:
        d = zlib.decompressobj(-15)
        las = d.decompress(data) + d.flush()
        if not d.eof or d.unused_data:
            die(f"{r['sample_id']}: deflate stream not cleanly terminated")
    else:
        las = data
    if len(las) != r["uncompressed_size"]:
        die(f"{r['sample_id']}: inflated {len(las)} != {r['uncompressed_size']}")
    if zlib.crc32(las) != r["crc32"]:
        die(f"{r['sample_id']}: CRC32 mismatch")
    return las, hashlib.sha256(span).hexdigest()


def las_layout(sid, las):
    """Check LAS 1.4 PDRF 6 rl 50 layout; return (offset_to_points, n_points)."""
    if las[:4] != b"LASF":
        die(f"{sid}: not LASF")
    if (las[24], las[25]) != (1, 4):
        die(f"{sid}: LAS version {las[24]}.{las[25]} != 1.4")
    hs = struct.unpack_from("<H", las, 94)[0]
    off = struct.unpack_from("<I", las, 96)[0]
    pf = las[104]
    rl = struct.unpack_from("<H", las, 105)[0]
    legacy = struct.unpack_from("<I", las, 107)[0]
    n = struct.unpack_from("<Q", las, 247)[0]
    evlr_off, n_evlr = struct.unpack_from("<QI", las, 235)
    if hs != 375:
        die(f"{sid}: header size {hs} != 375")
    if pf != PDRF or rl != RECORD_LEN:
        die(f"{sid}: point format {pf} / record length {rl} != {PDRF}/{RECORD_LEN}")
    if legacy not in (0, n):
        die(f"{sid}: legacy point count {legacy} inconsistent with {n}")
    if n_evlr != 0:
        die(f"{sid}: unexpected EVLRs ({n_evlr})")
    if off + n * RECORD_LEN != len(las):
        die(f"{sid}: offset {off} + {n}*{RECORD_LEN} != file size {len(las)}")
    if n < MIN_POINTS:
        die(f"{sid}: only {n} points (< {MIN_POINTS})")
    return off, n


def time_signature(r, vals):
    """Validate an ATL03 delta_time series; return stats dict."""
    sid = r["sample_id"]
    n = len(vals)
    for v in vals:
        if not math.isfinite(v):
            die(f"{sid}: non-finite delta_time")
    lo, hi = min(vals), max(vals)
    if not (EPOCH_WINDOW[0] <= lo and hi <= EPOCH_WINDOW[1]):
        die(f"{sid}: delta_time range {lo}..{hi} outside {EPOCH_WINDOW}")
    gstart = (r["granule_start"] - ATLAS_EPOCH).total_seconds()
    if not (gstart - 120.0 <= lo and hi <= gstart + 7200.0):
        die(f"{sid}: delta_time {lo}..{hi} not within granule window starting {gstart}")
    if lo == hi:
        die(f"{sid}: constant series")
    zero = neg = small = onlat = 0
    minpos = math.inf
    prev = vals[0]
    for v in vals[1:]:
        d = v - prev
        prev = v
        if d == 0.0:
            zero += 1
        elif d < 0.0:
            neg += 1
        else:
            if d < minpos:
                minpos = d
            if d <= LATTICE_MAX_STEP:
                small += 1
                q = d / PULSE
                if abs(q - round(q)) <= LATTICE_TOL and round(q) >= 1:
                    onlat += 1
    if small == 0:
        die(f"{sid}: no short positive steps")
    frac = onlat / small
    if frac < LATTICE_MIN_FRACTION:
        die(f"{sid}: only {frac:.5f} of short steps on the 1e-4 s pulse lattice")
    if not (0.95 * PULSE <= minpos <= 1.05 * PULSE):
        die(f"{sid}: minimum positive step {minpos} is not one pulse period")
    rep = zero / (n - 1)
    if rep < MIN_REPEAT_FRACTION:
        die(f"{sid}: repeat fraction {rep:.4f} < {MIN_REPEAT_FRACTION}")
    return dict(min=lo, max=hi, repeat_fraction=rep, negative_steps=neg,
                lattice_fraction=frac, min_positive_step=minpos)


def class_blocks(sid, classes, vals):
    """Build/validate path. classes: bytes of the classification byte per record.

    Require the SCuBA layout: only ASPRS classes 41 and 40, one class-41 run
    optionally followed by one class-40 run, each run non-decreasing in time,
    and at most one negative time step, sitting exactly at the 41->40 boundary.
    Return (n_class41, n_class40)."""
    n = len(vals)
    if len(classes) != n:
        die(f"{sid}: classification count {len(classes)} != {n}")
    other = set(classes) - {CLASS_SURFACE, CLASS_BATHY}
    if other:
        die(f"{sid}: unexpected classes {sorted(other)} (only 41/40 allowed)")
    k = classes.find(bytes([CLASS_BATHY]))
    if k == -1:
        k = n
    elif k == 0:
        die(f"{sid}: no leading class-41 block")
    elif classes.find(bytes([CLASS_SURFACE]), k) != -1:
        die(f"{sid}: class 41 reappears after the class-40 block (interleaved)")
    for i in range(1, n):
        if vals[i] < vals[i - 1] and i != k:
            die(f"{sid}: backward time step at record {i} inside a class block")
    return k, n - k


def cmd_validate(a):
    rows = read_sources(a.sources)
    inv = []
    tot_span = 0
    for i, r in enumerate(rows):
        las, sha = inflate_member(a.download_dir, r)
        off, n = las_layout(r["sample_id"], las)
        st = struct.Struct("<22xd20x")
        vals = [t[0] for t in st.iter_unpack(memoryview(las)[off:])]
        sig = time_signature(r, vals)
        n41, n40 = class_blocks(r["sample_id"], las[off + CLASS_OFF::RECORD_LEN], vals)
        tot_span += os.path.getsize(span_path(a.download_dir, r))
        inv.append((r["sample_id"], os.path.getsize(span_path(a.download_dir, r)), sha, n,
                    repr(sig["min"]), repr(sig["max"])))
        print(f"[{i + 1}/{len(rows)}] ok {r['sample_id']} points={n} "
              f"repeat={sig['repeat_fraction']:.3f} neg={sig['negative_steps']} "
              f"class41={n41} class40={n40}")
    out = os.path.join(a.download_dir, "download_inventory.tsv")
    with open(out + ".tmp", "w") as f:
        f.write("sample_id\tspan_bytes\tspan_sha256\tpoint_count\tdelta_time_min\tdelta_time_max\n")
        for row in inv:
            f.write("\t".join(map(str, row)) + "\n")
    os.replace(out + ".tmp", out)
    print(f"validated {len(rows)} spans, {tot_span} bytes; inventory {out}")


def manifest_series(recipe_dir):
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        m = tomllib.load(f)
    s = [x for x in m["series"] if x["id"] == SERIES_ID]
    if len(s) != 1:
        die("manifest series missing")
    return m, s[0]


def extract_build(las, off, n):
    # Build path: per-record slice copy of bytes 22..29 (no float parsing).
    mv = memoryview(las)
    parts = [mv[off + i * RECORD_LEN + GPS_OFF: off + i * RECORD_LEN + GPS_OFF + 8]
             for i in range(n)]
    raw = b"".join(parts)
    if sys.byteorder != "little":
        a = array("d", raw); a.byteswap(); raw = a.tobytes()
    return raw


def cmd_build(a):
    rows = read_sources(a.sources)
    root = a.data_root
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith(".bin") or fn.endswith(".tmp"):
            os.remove(os.path.join(out_dir, fn))
    index = []
    stats = []
    for i, r in enumerate(rows):
        las, sha_span = inflate_member(a.download_dir, r)
        off, n = las_layout(r["sample_id"], las)
        raw = extract_build(las, off, n)
        if len(raw) != 8 * n:
            die(f"{r['sample_id']}: extracted size mismatch")
        vals = array("d")
        vals.frombytes(raw)
        if sys.byteorder != "little":
            vals.byteswap()
        sig = time_signature(r, vals)
        n41, n40 = class_blocks(r["sample_id"], las[off + CLASS_OFF::RECORD_LEN], vals)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{r['sample_id']}.bin"
        tmp = os.path.join(root, rel + ".tmp")
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, os.path.join(root, rel))
        index.append(dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID, sample_id=r["sample_id"],
            sample_path=rel, numeric_kind="float", bit_width=64, float_format="ieee754",
            endianness="little", element_size_bytes=8, sample_size_bytes=len(raw),
            value_count=n, min=sig["min"], max=sig["max"],
            sha256=hashlib.sha256(raw).hexdigest(),
            source_zip=r["zip_key"], source_member=r["member_name"],
            source_crc32=f"{r['crc32']:08x}"))
        stats.append(dict(sample_id=r["sample_id"], points=n, n_class41=n41, n_class40=n40,
                          **sig))
        print(f"[{i + 1}/{len(rows)}] {r['sample_id']} n={n} bytes={len(raw)} "
              f"repeat={sig['repeat_fraction']:.3f} neg={sig['negative_steps']} "
              f"class41={n41} class40={n40}")
    counts = sorted(x["value_count"] for x in index)
    total_vals = sum(counts)
    total_bytes = sum(x["sample_size_bytes"] for x in index)
    med = (counts[(len(counts) - 1) // 2] + counts[len(counts) // 2]) / 2
    if not (total_vals >= FLOOR_VALUES or total_bytes >= 100_000):
        die("aggregate floor not met")
    if med < FLOOR_MEDIAN:
        die(f"median sample {med} < {FLOOR_MEDIAN}")
    if total_bytes > CAP_BYTES:
        die(f"total {total_bytes} exceeds cap")
    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w") as f:
        for x in index:
            f.write(json.dumps(x, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"), os.path.join(idx_dir, "samples.jsonl"))
    summary = dict(samples=len(index), total_values=total_vals, total_bytes=total_bytes,
                   median_values=med, min_values=counts[0], max_values=counts[-1],
                   negative_steps_total=sum(s["negative_steps"] for s in stats),
                   files_with_both_classes=sum(1 for s in stats if s["n_class40"] > 0),
                   files_surface_only=sum(1 for s in stats if s["n_class40"] == 0),
                   class41_total=sum(s["n_class41"] for s in stats),
                   class40_total=sum(s["n_class40"] for s in stats),
                   per_sample=stats)
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as f:
        json.dump(summary, f, indent=1)
    print(f"built samples={len(index)} values={total_vals} bytes={total_bytes} median={med}")
    _, s = manifest_series(a.recipe_dir)
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        print(f"WARNING: manifest sample_count/total_size_bytes ({s['sample_count']}/"
              f"{s['total_size_bytes']}) differ from realized ({len(index)}/{total_bytes})")


def cmd_verify(a):
    rows = read_sources(a.sources)
    root = a.data_root
    m, s = manifest_series(a.recipe_dir)
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as f:
        index = [json.loads(l) for l in f if l.strip()]
    if len(index) != len(rows):
        die(f"index rows {len(index)} != sources {len(rows)}")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(fn for fn in os.listdir(out_dir) if fn.endswith(".bin"))
    if len(on_disk) != len(rows):
        die(f"{len(on_disk)} sample files on disk, expected {len(rows)}")
    st = struct.Struct("<16xB5xd20x")
    total = 0
    counts = []
    both = surf = neg_total = 0
    for i, (r, x) in enumerate(zip(rows, index)):
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{r['sample_id']}.bin"
        exp = dict(dataset_id=DATASET_ID, series_id=SERIES_ID, sample_path=rel,
                   numeric_kind="float", bit_width=64, float_format="ieee754",
                   endianness="little", element_size_bytes=8)
        for k, v in exp.items():
            if x.get(k) != v:
                die(f"index row {i}: {k}={x.get(k)!r} != {v!r}")
        las, _ = inflate_member(a.download_dir, r)
        off, n = las_layout(r["sample_id"], las)
        # Independent path: unpack doubles, then repack them.
        recs = list(st.iter_unpack(memoryview(las)[off:]))
        vals = [t[1] for t in recs]
        # Independent class-block state machine: state 41 -> 40, never back.
        state = CLASS_SURFACE
        negs = 0
        nc = {CLASS_SURFACE: 0, CLASS_BATHY: 0}
        prev_t = None
        for j, (c, t) in enumerate(recs):
            if c not in nc:
                die(f"{r['sample_id']}: record {j} class {c} not in {{41, 40}}")
            if j == 0 and c != CLASS_SURFACE:
                die(f"{r['sample_id']}: first record is not class 41")
            switched = False
            if c != state:
                if state == CLASS_SURFACE and c == CLASS_BATHY:
                    state = CLASS_BATHY
                    switched = True
                else:
                    die(f"{r['sample_id']}: class 41 after class 40 at record {j}")
            nc[c] += 1
            if prev_t is not None and t < prev_t:
                negs += 1
                if not switched:
                    die(f"{r['sample_id']}: backward step at record {j} not at the 41->40 boundary")
            prev_t = t
        if negs > 1:
            die(f"{r['sample_id']}: {negs} negative steps")
        neg_total += negs
        if nc[CLASS_BATHY]:
            both += 1
        else:
            surf += 1
        if len(vals) != n:
            die(f"{r['sample_id']}: record count mismatch")
        ref = struct.pack(f"<{n}d", *vals)
        with open(os.path.join(root, rel), "rb") as f:
            got = f.read()
        if got != ref:
            die(f"{r['sample_id']}: sample bytes differ from re-extraction")
        if x["value_count"] != n or x["sample_size_bytes"] != 8 * n:
            die(f"{r['sample_id']}: index counts wrong")
        if x["sha256"] != hashlib.sha256(got).hexdigest():
            die(f"{r['sample_id']}: sha256 mismatch")
        stored = struct.unpack(f"<{n}d", got)
        if x["min"] != min(stored) or x["max"] != max(stored):
            die(f"{r['sample_id']}: index min/max differ from stored values")
        time_signature(r, stored)
        if len(set(stored)) < 100:
            die(f"{r['sample_id']}: fewer than 100 distinct values (degenerate)")
        total += len(got)
        counts.append(n)
        print(f"[{i + 1}/{len(rows)}] verified {r['sample_id']} n={n} "
              f"class41={nc[CLASS_SURFACE]} class40={nc[CLASS_BATHY]} neg={negs}")
    counts.sort()
    med = (counts[(len(counts) - 1) // 2] + counts[len(counts) // 2]) / 2
    if med < FLOOR_MEDIAN or sum(counts) < FLOOR_VALUES:
        die("floors not met")
    if total > CAP_BYTES:
        die("cap exceeded")
    if s["sample_count"] != len(rows):
        die(f"manifest sample_count {s['sample_count']} != {len(rows)}")
    if s["total_size_bytes"] != total:
        die(f"manifest total_size_bytes {s['total_size_bytes']} != {total}")
    if s["bit_width"] != 64 or s["numeric_kind"] != "float" or s["role"] != "primary":
        die("manifest series typing mismatch")
    # The whole series must not be a set of identical copies.
    if len(set(x["sha256"] for x in index)) != len(index):
        die("duplicate sample payloads")
    print(f"class blocks: {both} files 41+40, {surf} surface-only, {neg_total} negative steps")
    print(f"verify ok samples={len(rows)} values={sum(counts)} bytes={total} median={med}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("validate", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--sources", required=True)
        if name != "validate":
            p.add_argument("--data-root", required=True)
            p.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
