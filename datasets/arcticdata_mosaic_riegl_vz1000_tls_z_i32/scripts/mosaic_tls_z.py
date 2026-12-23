#!/usr/bin/env python3
"""MOSAiC TLS archive (Arctic Data Center doi:10.18739/A20863712): native LAS
int32 Z record codes of the highest-ScanPos single scan of every RiSCAN project.

Adapted from datasets/arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16/
scripts/mosaic_tls.py (same header/VLR validation), with the selection flipped
to the HIGHEST ScanPos, a scale/point-count assertion, and Z extraction.

Pure standard library. Subcommands:

  plan          rank the SINGLESCANS LAS of every multi-scan RiSCAN project by
                descending ScanPos (candidate order; first valid one is used)
  check-header  validate a probed 2 KiB header range (discover.sh fallback)
  make-sources  turn the chosen probed headers into sources.tsv (dedupe,
                disjointness from the reflectance recipe, fallback record)
  check-prefix  validate one downloaded prefix against its sources.tsv row
                (download.sh and build.sh); prints its sha256
  check-eml     check that the EML metadata still carries the CC0 dedication
  build         emit one int32 LE Z-code sample per pinned scan + index
  self-test     exercise the parser and extractor on a synthetic LAS

Network I/O is never done here (curl in the shell scripts does it).
"""
import argparse
import array
import collections
import hashlib
import html
import json
import os
import re
import struct
import sys
import urllib.parse

DATASET_ID = "arcticdata_mosaic_riegl_vz1000_tls_z_i32"
SERIES_ID = "mosaic_tls_z_i32"
BASE_URL = "https://arcticdata.io/data/10.18739/A20863712/mosaic_lidar_archive/"
# Site order is also the dedupe preference (the two projects present under
# both ROV/ and Snow1/ are mosaic_01*, the Snow1 scan-area series).
SITES = ("Snow1", "ROV", "RS", "met")
PREFIX_POINTS = 1_000_000
MIN_POINTS = 1_000_000
HEADER_SIZE = 375
POINT_OFFSET = 1060
RECORD_LENGTH = 34
PDRF = 1
PDRF1_CORE = 28
Z_FIELD_OFFSET = 8
SCALE = 0.00025
SYSTEM_ID = "EXTRACTION"
SOFTWARE = "rdbconvert 1.4.1 (r3054:3147)"
MAX_TOP_FRACTION = 0.20
MIN_DISTINCT = 1000
FNAME_RE = re.compile(r"^ScanPos(\d{3}) - SINGLESCANS - (\d{6}_\d{6})\.las$")
EB_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 8, 8: 8, 9: 4, 10: 8}
COLUMNS = [
    "site", "project", "scan_pos", "scan_ts", "selection", "file_name", "url", "size_bytes",
    "etag", "last_modified", "point_count", "creation_year", "creation_day",
    "z_scale", "z_offset", "z_min_m", "z_max_m", "header_sha256",
    "prefix_points", "prefix_bytes", "local_name", "prefix_sha256",
]


# ---------------------------------------------------------------- parsing
def parse_header(buf):
    """Parse a LAS 1.4 public header + VLRs; validate the RiSCAN export layout.

    Raises ValueError on any deviation (LAS 1.4, PDRF 1, 34-byte records,
    offset 1060, X/Y/Z scale 0.00025, >= 1,000,000 points, RIEGL extra bytes).
    """
    if len(buf) < POINT_OFFSET:
        raise ValueError(f"buffer too short for header: {len(buf)}")
    if buf[:4] != b"LASF":
        raise ValueError("signature is not LASF")
    vmaj, vmin = buf[24], buf[25]
    if (vmaj, vmin) != (1, 4):
        raise ValueError(f"LAS version {vmaj}.{vmin}, expected 1.4")
    sysid = buf[26:58].rstrip(b"\0 ").decode("ascii", "replace")
    software = buf[58:90].rstrip(b"\0 ").decode("ascii", "replace")
    day, year, hsize, offset, nvlr = struct.unpack_from("<HHHII", buf, 90)
    pdrf, reclen = struct.unpack_from("<BH", buf, 104)
    scale = struct.unpack_from("<3d", buf, 131)
    off = struct.unpack_from("<3d", buf, 155)
    max_x, min_x, max_y, min_y, max_z, min_z = struct.unpack_from("<6d", buf, 179)
    nevlr = struct.unpack_from("<I", buf, 243)[0]
    npts = struct.unpack_from("<Q", buf, 247)[0]
    if hsize != HEADER_SIZE:
        raise ValueError(f"header size {hsize} != {HEADER_SIZE}")
    if offset != POINT_OFFSET:
        raise ValueError(f"offset_to_point_data {offset} != {POINT_OFFSET}")
    if pdrf != PDRF or reclen != RECORD_LENGTH:
        raise ValueError(f"PDRF {pdrf} / record length {reclen}, expected {PDRF}/{RECORD_LENGTH}")
    if any(s != SCALE for s in scale):
        raise ValueError(f"scale {scale}, expected {SCALE} on all axes")
    if sysid != SYSTEM_ID or software != SOFTWARE:
        raise ValueError(f"system id {sysid!r} / software {software!r} unexpected")
    if nevlr != 0:
        raise ValueError(f"{nevlr} EVLRs, expected 0")
    if npts < MIN_POINTS:
        raise ValueError(f"point count {npts} < {MIN_POINTS}")
    if not (min_z <= max_z) or not all(v == v for v in off):
        raise ValueError("header Z bounds / offsets invalid")
    pos = hsize
    extra = None
    for _ in range(nvlr):
        if pos + 54 > offset:
            raise ValueError("VLR header runs past offset_to_point_data")
        user = buf[pos + 2:pos + 18].rstrip(b"\0").decode("ascii", "replace")
        rid, rlen = struct.unpack_from("<HH", buf, pos + 18)
        body = pos + 54
        if body + rlen > offset:
            raise ValueError("VLR body runs past offset_to_point_data")
        if user == "LASF_Spec" and rid == 4:
            if rlen % 192:
                raise ValueError(f"extra-bytes VLR length {rlen} not a multiple of 192")
            extra = []
            for j in range(rlen // 192):
                q = body + 192 * j
                extra.append({"name": buf[q + 4:q + 36].rstrip(b"\0").decode("ascii", "replace"),
                              "data_type": buf[q + 2]})
        pos = body + rlen
    if extra is None:
        raise ValueError("no LASF_Spec record 4 (extra bytes) VLR")
    if [e["name"] for e in extra] != ["Amplitude", "Reflectance", "Deviation"]:
        raise ValueError(f"extra-bytes names {[e['name'] for e in extra]}")
    if PDRF1_CORE + sum(EB_TYPE_SIZE.get(e["data_type"], 0) for e in extra) != reclen:
        raise ValueError("extra-bytes sizes do not fill the record")
    # Code window implied by the header bounds (+-2 codes of rounding slack).
    zc_lo = int(round((min_z - off[2]) / SCALE)) - 2
    zc_hi = int(round((max_z - off[2]) / SCALE)) + 2
    return {
        "creation_day": day, "creation_year": year, "offset": offset,
        "pdrf": pdrf, "record_length": reclen, "point_count": npts,
        "scale": scale, "z_offset": off[2], "z_min_m": min_z, "z_max_m": max_z,
        "z_code_lo": zc_lo, "z_code_hi": zc_hi,
    }


def extract_z(records, n, reclen=RECORD_LENGTH):
    """Return the little-endian int32 bytes of record bytes 8..11 of n records."""
    if len(records) < n * reclen:
        raise ValueError("record buffer shorter than requested point count")
    out = bytearray(4 * n)
    end = n * reclen
    for k in range(4):
        out[k::4] = records[Z_FIELD_OFFSET + k:end:reclen]
    return bytes(out)


def stats_int32(raw):
    arr = array.array("i")
    assert arr.itemsize == 4
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    cnt = collections.Counter(arr)
    top_value, top_count = cnt.most_common(1)[0]
    return {
        "value_count": len(arr), "min": min(arr), "max": max(arr),
        "distinct": len(cnt), "top_value": top_value,
        "top_fraction": top_count / len(arr),
    }


def degeneracy_problems(st):
    probs = []
    if st["distinct"] < MIN_DISTINCT:
        probs.append(f"only {st['distinct']} distinct values")
    if st["top_fraction"] > MAX_TOP_FRACTION:
        probs.append(f"value {st['top_value']} fills {st['top_fraction']:.3f}")
    if st["min"] == st["max"]:
        probs.append("constant")
    return probs


# ---------------------------------------------------------------- sources
def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != COLUMNS:
            raise SystemExit(f"FATAL: unexpected sources.tsv header {header}")
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            vals = line.split("\t")
            if len(vals) != len(COLUMNS):
                raise SystemExit(f"FATAL: malformed sources.tsv line: {line[:120]}")
            rows.append(dict(zip(COLUMNS, vals)))
    return rows


def sample_name(row):
    return f"{row['scan_ts']}_{row['site']}_{row['project'].split('.')[0]}_ScanPos{row['scan_pos']}.z_i32.bin"


def check_prefix_file(path, row):
    """Validate a downloaded prefix file; return (header dict, sha256, bytes)."""
    size = os.path.getsize(path)
    want = int(row["prefix_bytes"])
    if size != want:
        raise ValueError(f"{path}: {size} bytes, expected {want}")
    with open(path, "rb") as fh:
        data = fh.read()
    hdr = parse_header(data)
    if hdr["point_count"] != int(row["point_count"]):
        raise ValueError(f"point count {hdr['point_count']} != pinned {row['point_count']}")
    if (hdr["creation_year"], hdr["creation_day"]) != (int(row["creation_year"]), int(row["creation_day"])):
        raise ValueError("creation date differs from pinned")
    hsha = hashlib.sha256(data[:POINT_OFFSET]).hexdigest()
    if hsha != row["header_sha256"]:
        raise ValueError(f"header sha256 {hsha} != pinned {row['header_sha256']}")
    npre = int(row["prefix_points"])
    if npre != PREFIX_POINTS or want != POINT_OFFSET + npre * RECORD_LENGTH:
        raise ValueError("prefix geometry inconsistent")
    recs = memoryview(data)[POINT_OFFSET:]
    for i in (0, npre // 2, npre - 1):
        t = struct.unpack_from("<d", recs, i * RECORD_LENGTH + 20)[0]
        rb = recs[i * RECORD_LENGTH + 14]
        if not (t == t and -1e9 < t < 1e10) or not (1 <= (rb & 7) <= 7):
            raise ValueError(f"record {i} looks invalid (gps_time {t}, return byte {rb})")
    # Every Z code must lie inside the header's Z bounds (semantic check).
    zarr = array.array("i")
    zarr.frombytes(extract_z(recs, npre))
    if sys.byteorder != "little":
        zarr.byteswap()
    zmin, zmax = min(zarr), max(zarr)
    if zmin < hdr["z_code_lo"] or zmax > hdr["z_code_hi"]:
        raise ValueError(f"Z codes {zmin}..{zmax} outside header window {hdr['z_code_lo']}..{hdr['z_code_hi']}")
    sha = hashlib.sha256(data).hexdigest()
    if row["prefix_sha256"] and sha != row["prefix_sha256"]:
        raise ValueError(f"prefix sha256 {sha} != pinned {row['prefix_sha256']}")
    return hdr, sha, data


# ---------------------------------------------------------------- commands
def listing_links(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    return [html.unescape(h) for h in re.findall(r'href="([^"?/][^"]*)"', text)]


def cmd_plan(args):
    """One line per candidate scan: site project rank scan_pos ts name url.

    Rank 0 is the highest ScanPos of the project; discover.sh probes ranks in
    order and keeps the first that validates. Single-scan projects are skipped
    (their only scan is the one the reflectance recipe already used).
    """
    total = projects = skipped = 0
    for site in SITES:
        dirs = [h[:-1] for h in listing_links(os.path.join(args.listing_dir, f"{site}.html")) if h.endswith("/")]
        for proj in dirs:
            proj_name = urllib.parse.unquote(proj)
            lst = os.path.join(args.listing_dir, f"{site}__{proj_name}.html")
            scans = []
            for h in listing_links(lst):
                name = urllib.parse.unquote(h)
                m = FNAME_RE.match(name)
                if m:
                    scans.append((int(m.group(1)), m.group(2), name))
            if not scans:
                raise SystemExit(f"FATAL: no SINGLESCANS LAS in {site}/{proj_name}")
            total += len(scans)
            if len(scans) < 2:
                skipped += 1
                print(f"skip single-scan project {site}/{proj_name}", file=sys.stderr)
                continue
            projects += 1
            # Never fall back to the lowest ScanPos (that file is the
            # reflectance recipe's source).
            ranked = sorted(scans, reverse=True)[:-1]
            for rank, (pos, ts, name) in enumerate(ranked):
                url = (BASE_URL + urllib.parse.quote(site) + "/" + urllib.parse.quote(proj_name) +
                       "/lasfiles/" + urllib.parse.quote(name))
                print("\t".join((site, proj_name, str(rank), f"{pos:03d}", ts, name, url)))
    print(f"multi_scan_projects={projects} skipped_single_scan={skipped} las_files={total}", file=sys.stderr)


def cmd_check_header(args):
    with open(args.file, "rb") as fh:
        data = fh.read()
    try:
        parse_header(data)
    except ValueError as exc:
        print(f"INVALID {args.file}: {exc}")
        raise SystemExit(1)
    print("ok")


def parse_http_headers(path):
    with open(path, encoding="latin-1", newline="") as fh:
        text = fh.read()
    block = re.split(r"\r?\n\r?\n", text.strip())[-1]
    status = block.splitlines()[0]
    hdrs = {}
    for line in block.splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    return status, hdrs


def cmd_make_sources(args):
    """args.chosen: site project rank scan_pos ts name url reason (one per project)."""
    chosen = [line.rstrip("\n").split("\t") for line in open(args.chosen, encoding="utf-8") if line.strip()]
    excluded = set()
    if args.exclude_sources and os.path.exists(args.exclude_sources):
        with open(args.exclude_sources, encoding="utf-8") as fh:
            cols = fh.readline().rstrip("\n").split("\t")
            ui = cols.index("url")
            for line in fh:
                if line.strip():
                    excluded.add(line.rstrip("\n").split("\t")[ui])
    seen = {}
    rows = []
    for site, proj, rank, pos, ts, name, url, reason in chosen:
        if url in excluded:
            raise SystemExit(f"FATAL: {url} is already a source of the reflectance recipe")
        key = f"{site}__{proj}__ScanPos{pos}"
        data = open(os.path.join(args.probe_dir, key + ".bin"), "rb").read()
        status, hdrs = parse_http_headers(os.path.join(args.probe_dir, key + ".headers"))
        if " 206" not in status:
            raise SystemExit(f"FATAL: {key}: status {status}")
        m = re.match(r"bytes 0-(\d+)/(\d+)$", hdrs.get("content-range", ""))
        if not m:
            raise SystemExit(f"FATAL: {key}: content-range {hdrs.get('content-range')}")
        size = int(m.group(2))
        hdr = parse_header(data)
        if size != POINT_OFFSET + hdr["point_count"] * RECORD_LENGTH:
            raise SystemExit(f"FATAL: {key}: size {size} != offset + points*34")
        hsha = hashlib.sha256(data[:POINT_OFFSET]).hexdigest()
        sig = (ts, hdr["point_count"], size, hsha)
        if sig in seen:
            print(f"dedupe: {site}/{proj} ScanPos{pos} duplicates {seen[sig]}", file=sys.stderr)
            continue
        seen[sig] = f"{site}/{proj}"
        selection = "highest" if rank == "0" else f"fallback_rank{rank}:{reason}"
        rows.append({
            "site": site, "project": proj, "scan_pos": pos, "scan_ts": ts, "selection": selection,
            "file_name": name, "url": url, "size_bytes": str(size),
            "etag": hdrs.get("etag", "").strip('"'), "last_modified": hdrs.get("last-modified", ""),
            "point_count": str(hdr["point_count"]),
            "creation_year": str(hdr["creation_year"]), "creation_day": str(hdr["creation_day"]),
            "z_scale": repr(hdr["scale"][2]), "z_offset": repr(hdr["z_offset"]),
            "z_min_m": repr(hdr["z_min_m"]), "z_max_m": repr(hdr["z_max_m"]),
            "header_sha256": hsha, "prefix_points": str(PREFIX_POINTS),
            "prefix_bytes": str(POINT_OFFSET + PREFIX_POINTS * RECORD_LENGTH),
            "local_name": f"{site}__{proj}__ScanPos{pos}.prefix.las", "prefix_sha256": "",
        })
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(COLUMNS) + "\n")
        for r in rows:
            fh.write("\t".join(r[c] for c in COLUMNS) + "\n")
    print(f"scans={len(rows)} prefix_bytes={sum(int(r['prefix_bytes']) for r in rows)}", file=sys.stderr)


def cmd_check_prefix(args):
    rows = {r["local_name"]: r for r in read_sources(args.sources)}
    row = rows.get(args.name)
    if row is None:
        raise SystemExit(f"FATAL: {args.name} not in sources.tsv")
    try:
        _, sha, _ = check_prefix_file(args.file, row)
    except ValueError as exc:
        print(f"INVALID {args.name}: {exc}", file=sys.stderr)
        raise SystemExit(1)
    print(sha)


def cmd_check_eml(args):
    text = open(args.file, encoding="utf-8", errors="replace").read()
    need = [
        "This work is dedicated to the public domain under the Creative Commons Universal 1.0 Public Domain Dedication",
        "creativecommons.org/publicdomain/zero/1.0",
        "Riegl VZ1000",
    ]
    for s in need:
        if s not in re.sub(r"\s+", " ", text):
            raise SystemExit(f"FATAL: EML lacks {s!r}")
    print("eml=ok (CC0 dedication and Riegl VZ1000 present)")


def cmd_build(args):
    rows = read_sources(args.sources)
    dl = os.path.join(args.data_root, "downloads", DATASET_ID, "las")
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(args.data_root, "index", DATASET_ID)
    filt_dir = os.path.join(args.data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin") or f.endswith(".tmp"):
            os.remove(os.path.join(out_dir, f))
    index_rows = []
    stats = []
    for row in rows:
        path = os.path.join(dl, row["local_name"])
        try:
            hdr, sha_in, data = check_prefix_file(path, row)
        except (ValueError, OSError) as exc:
            raise SystemExit(f"FATAL: {row['local_name']}: {exc}")
        n = int(row["prefix_points"])
        raw = extract_z(memoryview(data)[POINT_OFFSET:], n)
        st = stats_int32(raw)
        probs = degeneracy_problems(st)
        if probs:
            raise SystemExit(f"FATAL: {row['local_name']}: degenerate: {'; '.join(probs)}")
        name = sample_name(row)
        tmp = os.path.join(out_dir, name + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(raw)
        os.replace(tmp, os.path.join(out_dir, name))
        sha = hashlib.sha256(raw).hexdigest()
        span = st["max"] - st["min"]
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(raw), "value_count": n,
            "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
            "top_fraction": round(st["top_fraction"], 6), "sha256": sha,
            "site": row["site"], "project": row["project"], "scan_pos": row["scan_pos"],
            "scan_ts": row["scan_ts"], "selection": row["selection"], "source_url": row["url"],
            "source_point_count": int(row["point_count"]), "source_prefix_sha256": sha_in,
            "z_scale": float(row["z_scale"]), "z_offset": float(row["z_offset"]),
        })
        stats.append({"sample": name, "span": span, **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in st.items()}})
        print(f"sample {name} n={n} min={st['min']} max={st['max']} span={span} distinct={st['distinct']} "
              f"top={st['top_fraction']:.4f}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_v = sum(r["value_count"] for r in index_rows)
    total_b = sum(r["sample_size_bytes"] for r in index_rows)
    wide = sum(1 for s in stats if s["span"] > 65535)
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"samples": len(index_rows), "values": total_v, "bytes": total_b,
                   "samples_span_beyond_int16": wide, "per_sample": stats}, fh, indent=1)
    print(f"samples={len(index_rows)} values={total_v} bytes={total_b} span>65535 in {wide}")


# ---------------------------------------------------------------- self-test
def synth_las(npts, z_values, scale=SCALE, pdrf=PDRF, version=(1, 4), zbounds=None):
    hdr = bytearray(HEADER_SIZE)
    hdr[0:4] = b"LASF"
    hdr[24], hdr[25] = version
    hdr[26:26 + len(SYSTEM_ID)] = SYSTEM_ID.encode()
    hdr[58:58 + len(SOFTWARE)] = SOFTWARE.encode()
    struct.pack_into("<HHHII", hdr, 90, 46, 2021, HEADER_SIZE, POINT_OFFSET, 2)
    struct.pack_into("<BHI", hdr, 104, pdrf, RECORD_LENGTH, npts)
    struct.pack_into("<3d", hdr, 131, SCALE, SCALE, scale)
    zoff = 12.5
    struct.pack_into("<3d", hdr, 155, -10.0, -52.0, zoff)
    lo, hi = zbounds or (min(z_values), max(z_values))
    struct.pack_into("<6d", hdr, 179, 50.0, -50.0, 50.0, -50.0, zoff + hi * SCALE, zoff + lo * SCALE)
    struct.pack_into("<Q", hdr, 247, npts)
    eb = bytearray()
    for nm in ("Amplitude", "Reflectance", "Deviation"):
        d = bytearray(192)
        d[2] = 4
        d[4:4 + len(nm)] = nm.encode()
        eb += d
    v2 = bytearray(54)
    v2[2:11] = b"LASF_Spec"
    struct.pack_into("<HH", v2, 18, 4, len(eb))
    v1len = POINT_OFFSET - HEADER_SIZE - 54 - 54 - len(eb)
    v1 = bytearray(54)
    v1[2:17] = b"LASF_Projection"
    struct.pack_into("<HH", v1, 18, 2112, v1len)
    buf = bytes(hdr) + bytes(v1) + bytes(v1len) + bytes(v2) + bytes(eb)
    assert len(buf) == POINT_OFFSET
    recs = bytearray()
    for i in range(npts):
        recs += struct.pack("<iiiHBBbBHdhhh", 1000 * i - 7, -i, z_values[i], 1000 + i, 0x11, 0, 0, 0, 0,
                            100.0 + i, -1500, -1400 + i % 50, i % 5)
    return buf + bytes(recs)


def cmd_self_test(_args):
    global MIN_POINTS
    saved = MIN_POINTS
    MIN_POINTS = 1
    try:
        n = 600
        vals = [(-98403 + (i * 7919) % 150000) * (1 if i % 3 else -1) for i in range(n)]
        vals[5] = -2**31
        vals[6] = 2**31 - 1
        las = synth_las(n, vals)
        hdr = parse_header(las)
        assert hdr["point_count"] == n and hdr["z_code_lo"] <= min(vals) and hdr["z_code_hi"] >= max(vals)
        raw = extract_z(memoryview(las)[POINT_OFFSET:], n)
        got = list(struct.unpack(f"<{n}i", raw))
        ref = [r[2] for r in struct.iter_unpack("<iiiHBBbBHdhhh", las[POINT_OFFSET:])]
        assert got == vals == ref, "extract mismatch"
        st = stats_int32(raw)
        assert st["min"] == -2**31 and st["max"] == 2**31 - 1 and st["distinct"] == len(set(vals))
        for bad, kw in (("scale", {"scale": 0.001}), ("pdrf", {"pdrf": 3}), ("version", {"version": (1, 2)})):
            try:
                parse_header(synth_las(4, [0, 1, 2, 3], **kw))
            except ValueError:
                continue
            raise AssertionError(f"self-test: bad {bad} accepted")
    finally:
        MIN_POINTS = saved
    try:
        parse_header(synth_las(4, [0, 1, 2, 3]))
    except ValueError:
        pass
    else:
        raise AssertionError("self-test: point count below minimum accepted")
    print("self-test=ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan"); p.add_argument("--listing-dir", required=True)
    p = sub.add_parser("check-header"); p.add_argument("--file", required=True)
    p = sub.add_parser("make-sources"); p.add_argument("--chosen", required=True)
    p.add_argument("--probe-dir", required=True); p.add_argument("--out", required=True)
    p.add_argument("--exclude-sources", default="")
    p = sub.add_parser("check-prefix"); p.add_argument("--sources", required=True)
    p.add_argument("--name", required=True); p.add_argument("--file", required=True)
    p = sub.add_parser("check-eml"); p.add_argument("--file", required=True)
    p = sub.add_parser("build"); p.add_argument("--sources", required=True); p.add_argument("--data-root", required=True)
    sub.add_parser("self-test")
    args = ap.parse_args()
    {"plan": cmd_plan, "check-header": cmd_check_header, "make-sources": cmd_make_sources,
     "check-prefix": cmd_check_prefix, "check-eml": cmd_check_eml, "build": cmd_build,
     "self-test": cmd_self_test}[args.cmd](args)


if __name__ == "__main__":
    main()
