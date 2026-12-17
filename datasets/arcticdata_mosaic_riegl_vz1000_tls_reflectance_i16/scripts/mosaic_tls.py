#!/usr/bin/env python3
"""MOSAiC TLS archive (Arctic Data Center doi:10.18739/A20863712) helpers.

Pure standard library. Subcommands:

  plan          list the lowest-ScanPos LAS of every RiSCAN project from the
                Apache listings fetched by discover.sh
  make-sources  turn the probed 2 KiB header range GETs into sources.tsv
                (dedupe + validation)
  check-prefix  validate one downloaded prefix file against its sources.tsv row
                (used by download.sh and build.sh); prints its sha256
  check-eml     check that the EML metadata still carries the CC0 dedication
  build         emit one int16 LE Reflectance sample per pinned scan + index
  self-test     exercise the header parser and extractor on a synthetic LAS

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

DATASET_ID = "arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16"
SERIES_ID = "mosaic_tls_reflectance_i16"
BASE_URL = "https://arcticdata.io/data/10.18739/A20863712/mosaic_lidar_archive/"
# Site order is also the dedupe preference: the two projects present under
# both ROV/ and Snow1/ are named mosaic_01*, the Snow1 scan-area series.
SITES = ("Snow1", "ROV", "RS", "met")
PREFIX_POINTS = 1_500_000
HEADER_SIZE = 375
POINT_OFFSET = 1060
RECORD_LENGTH = 34
PDRF = 1
PDRF1_CORE = 28
SYSTEM_ID = "EXTRACTION"
SOFTWARE = "rdbconvert 1.4.1 (r3054:3147)"
NO_DATA = -32768
MAX_NODATA_FRACTION = 0.05
MAX_TOP_FRACTION = 0.20
MIN_DISTINCT = 200
FNAME_RE = re.compile(r"^ScanPos(\d{3}) - SINGLESCANS - (\d{6}_\d{6})\.las$")
EB_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 8, 8: 8, 9: 4, 10: 8}
COLUMNS = [
    "site", "project", "scan_pos", "scan_ts", "file_name", "url", "size_bytes",
    "etag", "last_modified", "point_count", "creation_year", "creation_day",
    "header_sha256", "prefix_points", "prefix_bytes", "local_name", "prefix_sha256",
]


# ---------------------------------------------------------------- parsing
def parse_header(buf):
    """Parse a LAS 1.4 public header + VLRs; validate the fixed layout.

    Returns a dict with the fields used downstream; raises ValueError on any
    deviation from the expected RiSCAN SINGLESCANS export layout.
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
    nevlr = struct.unpack_from("<I", buf, 243)[0]
    npts = struct.unpack_from("<Q", buf, 247)[0]
    if hsize != HEADER_SIZE:
        raise ValueError(f"header size {hsize} != {HEADER_SIZE}")
    if offset != POINT_OFFSET:
        raise ValueError(f"offset_to_point_data {offset} != {POINT_OFFSET}")
    if pdrf != PDRF or reclen != RECORD_LENGTH:
        raise ValueError(f"PDRF {pdrf} / record length {reclen}, expected {PDRF}/{RECORD_LENGTH}")
    if sysid != SYSTEM_ID or software != SOFTWARE:
        raise ValueError(f"system id {sysid!r} / software {software!r} unexpected")
    if nevlr != 0:
        raise ValueError(f"{nevlr} EVLRs, expected 0")
    if npts <= 0:
        raise ValueError("zero point count")
    # Walk the VLRs; require the RIEGL extra-bytes record (LASF_Spec 4).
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
                dtype, opts = buf[q + 2], buf[q + 3]
                name = buf[q + 4:q + 36].rstrip(b"\0").decode("ascii", "replace")
                scale = struct.unpack_from("<d", buf, q + 112)[0]
                nodata = struct.unpack_from("<q", buf, q + 40)[0]
                desc = buf[q + 160:q + 192].rstrip(b"\0").decode("ascii", "replace")
                extra.append({"name": name, "data_type": dtype, "options": opts,
                              "scale": scale, "no_data": nodata, "description": desc})
        pos = body + rlen
    if extra is None:
        raise ValueError("no LASF_Spec record 4 (extra bytes) VLR")
    names = [e["name"] for e in extra]
    if names != ["Amplitude", "Reflectance", "Deviation"]:
        raise ValueError(f"extra-bytes names {names}")
    for e in extra:
        if e["data_type"] != 4:
            raise ValueError(f"extra byte {e['name']} data_type {e['data_type']} != 4 (int16)")
    for e in extra[:2]:
        if not (e["options"] & 0x08) or abs(e["scale"] - 0.01) > 1e-12:
            raise ValueError(f"extra byte {e['name']} does not declare scale 0.01 "
                             f"(options {e['options']}, scale {e['scale']})")
    refl = extra[1]
    if not (refl["options"] & 0x01) or refl["no_data"] != NO_DATA:
        raise ValueError(f"Reflectance no_data not declared as {NO_DATA}")
    if refl["description"] != "Echo signal reflectance [dB]":
        raise ValueError(f"Reflectance description {refl['description']!r}")
    sizes = [EB_TYPE_SIZE[e["data_type"]] for e in extra]
    if PDRF1_CORE + sum(sizes) != reclen:
        raise ValueError("extra-bytes sizes do not fill the record")
    refl_offset = PDRF1_CORE + sizes[0]
    return {
        "version": f"{vmaj}.{vmin}", "system_id": sysid, "software": software,
        "creation_day": day, "creation_year": year, "offset": offset,
        "pdrf": pdrf, "record_length": reclen, "point_count": npts,
        "reflectance_offset": refl_offset, "extra_bytes": extra,
    }


def extract_reflectance(records, n, refl_offset, reclen=RECORD_LENGTH):
    """Return the little-endian int16 bytes of field refl_offset of n records."""
    if len(records) < n * reclen:
        raise ValueError("record buffer shorter than requested point count")
    out = bytearray(2 * n)
    out[0::2] = records[refl_offset:n * reclen:reclen]
    out[1::2] = records[refl_offset + 1:n * reclen:reclen]
    return bytes(out)


def stats_int16(raw):
    arr = array.array("h")
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    cnt = collections.Counter(arr)
    top_value, top_count = cnt.most_common(1)[0]
    return {
        "value_count": len(arr), "min": min(arr), "max": max(arr),
        "distinct": len(cnt), "nodata_count": cnt.get(NO_DATA, 0),
        "top_value": top_value, "top_fraction": top_count / len(arr),
        "mean": sum(arr) / len(arr),
    }


def degeneracy_problems(st):
    probs = []
    if st["distinct"] < MIN_DISTINCT:
        probs.append(f"only {st['distinct']} distinct values")
    if st["top_fraction"] > MAX_TOP_FRACTION:
        probs.append(f"value {st['top_value']} fills {st['top_fraction']:.3f}")
    if st["nodata_count"] > MAX_NODATA_FRACTION * st["value_count"]:
        probs.append(f"{st['nodata_count']} no-data sentinels")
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
    return f"{row['scan_ts']}_{row['site']}_{row['project'].split('.')[0]}_ScanPos{row['scan_pos']}.reflectance_i16.bin"


def check_prefix_file(path, row):
    """Validate a downloaded prefix file; return (header dict, sha256)."""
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
    if npre != min(PREFIX_POINTS, hdr["point_count"]) or want != POINT_OFFSET + npre * RECORD_LENGTH:
        raise ValueError("prefix geometry inconsistent with header")
    # Semantic sanity on the records: finite GPS times, return numbers 1..7.
    recs = memoryview(data)[POINT_OFFSET:]
    for i in (0, npre // 2, npre - 1):
        t = struct.unpack_from("<d", recs, i * RECORD_LENGTH + 20)[0]
        rb = recs[i * RECORD_LENGTH + 14]
        if not (t == t and -1e9 < t < 1e10) or not (1 <= (rb & 7) <= 7):
            raise ValueError(f"record {i} looks invalid (gps_time {t}, return byte {rb})")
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
    out = []
    total = 0
    for site in SITES:
        projects = [h[:-1] for h in listing_links(os.path.join(args.listing_dir, f"{site}.html")) if h.endswith("/")]
        for proj in projects:
            lst = os.path.join(args.listing_dir, f"{site}__{urllib.parse.unquote(proj)}.html")
            scans = []
            for h in listing_links(lst):
                name = urllib.parse.unquote(h)
                m = FNAME_RE.match(name)
                if m:
                    scans.append((int(m.group(1)), m.group(2), name))
            if not scans:
                raise SystemExit(f"FATAL: no SINGLESCANS LAS in {site}/{proj}")
            total += len(scans)
            pos, ts, name = min(scans)
            proj_name = urllib.parse.unquote(proj)
            url = (BASE_URL + urllib.parse.quote(site) + "/" + urllib.parse.quote(proj_name) +
                   "/lasfiles/" + urllib.parse.quote(name))
            out.append((site, proj_name, f"{pos:03d}", ts, name, url))
    for r in out:
        print("\t".join(r))
    print(f"projects={len(out)} las_files={total}", file=sys.stderr)


def parse_http_headers(path):
    with open(path, encoding="latin-1", newline="") as fh:
        text = fh.read()
    # Keep the last response block (proxies add a CONNECT block first).
    block = re.split(r"\r?\n\r?\n", text.strip())[-1]
    status = block.splitlines()[0]
    hdrs = {}
    for line in block.splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    return status, hdrs


def cmd_make_sources(args):
    plan = [line.rstrip("\n").split("\t") for line in open(args.plan, encoding="utf-8") if line.strip()]
    seen = {}
    rows = []
    for site, proj, pos, ts, name, url in plan:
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
        npre = min(PREFIX_POINTS, hdr["point_count"])
        rows.append({
            "site": site, "project": proj, "scan_pos": pos, "scan_ts": ts, "file_name": name,
            "url": url, "size_bytes": str(size), "etag": hdrs.get("etag", "").strip('"'),
            "last_modified": hdrs.get("last-modified", ""), "point_count": str(hdr["point_count"]),
            "creation_year": str(hdr["creation_year"]), "creation_day": str(hdr["creation_day"]),
            "header_sha256": hsha, "prefix_points": str(npre),
            "prefix_bytes": str(POINT_OFFSET + npre * RECORD_LENGTH),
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
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))
    index_rows = []
    stats = []
    for row in rows:
        path = os.path.join(dl, row["local_name"])
        try:
            hdr, sha_in, data = check_prefix_file(path, row)
        except (ValueError, OSError) as exc:
            raise SystemExit(f"FATAL: {row['local_name']}: {exc}")
        if hdr["reflectance_offset"] != 30:
            raise SystemExit("FATAL: unexpected Reflectance offset")
        n = int(row["prefix_points"])
        raw = extract_reflectance(memoryview(data)[POINT_OFFSET:], n, hdr["reflectance_offset"])
        st = stats_int16(raw)
        probs = degeneracy_problems(st)
        if probs:
            raise SystemExit(f"FATAL: {row['local_name']}: degenerate: {'; '.join(probs)}")
        name = sample_name(row)
        tmp = os.path.join(out_dir, name + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(raw)
        os.replace(tmp, os.path.join(out_dir, name))
        sha = hashlib.sha256(raw).hexdigest()
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": n,
            "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
            "nodata_count": st["nodata_count"], "sha256": sha,
            "site": row["site"], "project": row["project"], "scan_pos": row["scan_pos"],
            "scan_ts": row["scan_ts"], "source_url": row["url"],
            "source_point_count": int(row["point_count"]), "source_prefix_sha256": sha_in,
        })
        stats.append({"sample": name, **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in st.items()}})
        print(f"sample {name} n={n} min={st['min']} max={st['max']} distinct={st['distinct']} "
              f"nodata={st['nodata_count']} top={st['top_fraction']:.4f} mean={st['mean']:.1f}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_v = sum(r["value_count"] for r in index_rows)
    total_b = sum(r["sample_size_bytes"] for r in index_rows)
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"samples": len(index_rows), "values": total_v, "bytes": total_b, "per_sample": stats}, fh, indent=1)
    print(f"samples={len(index_rows)} values={total_v} bytes={total_b}")


# ---------------------------------------------------------------- self-test
def synth_las(npts, refl_values, names=("Amplitude", "Reflectance", "Deviation"), scale=0.01,
              pdrf=PDRF, version=(1, 4)):
    hdr = bytearray(HEADER_SIZE)
    hdr[0:4] = b"LASF"
    hdr[24], hdr[25] = version
    hdr[26:26 + len(SYSTEM_ID)] = SYSTEM_ID.encode()
    hdr[58:58 + len(SOFTWARE)] = SOFTWARE.encode()
    struct.pack_into("<HHHII", hdr, 90, 46, 2021, HEADER_SIZE, POINT_OFFSET, 2)
    struct.pack_into("<BHI", hdr, 104, pdrf, RECORD_LENGTH, npts)
    struct.pack_into("<Q", hdr, 247, npts)
    # VLR 1: projection placeholder with length so that VLRs end at 1060.
    eb = bytearray()
    for i, nm in enumerate(names):
        d = bytearray(192)
        d[2] = 4
        d[3] = 15 if i < 2 else 7
        d[4:4 + len(nm)] = nm.encode()
        struct.pack_into("<q", d, 40, -32768 if i < 2 else -1)
        struct.pack_into("<d", d, 112, scale if i < 2 else 0.0)
        desc = {0: "Echo signal amplitude [dB]", 1: "Echo signal reflectance [dB]"}.get(i, "Pulse shape deviation")
        d[160:160 + len(desc)] = desc.encode()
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
        recs += struct.pack("<iiiHBBbBHdhhh", i, -i, 7, 1000 + i, 0x11, 0, 0, 0, 0, 100.0 + i,
                            (refl_values[i] + 1600) & 0x7FFF, refl_values[i], i % 5)
    return buf + bytes(recs)


def cmd_self_test(_args):
    vals = [(-1500 + (i * 37) % 900) if i % 11 else (2863 if i % 2 else -32768) for i in range(500)]
    las = synth_las(500, vals)
    hdr = parse_header(las)
    assert hdr["reflectance_offset"] == 30 and hdr["point_count"] == 500
    raw = extract_reflectance(memoryview(las)[POINT_OFFSET:], 500, 30)
    got = list(struct.unpack(f"<{500}h", raw))
    ref = [r[11] for r in struct.iter_unpack("<iiiHBBbBHdhhh", las[POINT_OFFSET:])]
    assert got == vals == ref, "extract mismatch"
    st = stats_int16(raw)
    assert st["nodata_count"] == sum(1 for v in vals if v == NO_DATA) and st["min"] == -32768
    for bad, kw in (("names", {"names": ("Reflectance", "Amplitude", "Deviation")}),
                    ("scale", {"scale": 0.001}), ("pdrf", {"pdrf": 3}), ("version", {"version": (1, 2)})):
        try:
            parse_header(synth_las(4, [0, 1, 2, 3], **kw))
        except ValueError:
            continue
        raise AssertionError(f"self-test: bad {bad} accepted")
    print("self-test=ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan"); p.add_argument("--listing-dir", required=True)
    p = sub.add_parser("make-sources"); p.add_argument("--plan", required=True)
    p.add_argument("--probe-dir", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("check-prefix"); p.add_argument("--sources", required=True)
    p.add_argument("--name", required=True); p.add_argument("--file", required=True)
    p = sub.add_parser("check-eml"); p.add_argument("--file", required=True)
    p = sub.add_parser("build"); p.add_argument("--sources", required=True); p.add_argument("--data-root", required=True)
    sub.add_parser("self-test")
    args = ap.parse_args()
    {"plan": cmd_plan, "make-sources": cmd_make_sources, "check-prefix": cmd_check_prefix,
     "check-eml": cmd_check_eml, "build": cmd_build, "self-test": cmd_self_test}[args.cmd](args)


if __name__ == "__main__":
    main()
