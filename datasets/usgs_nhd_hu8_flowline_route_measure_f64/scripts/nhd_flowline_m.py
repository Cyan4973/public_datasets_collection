#!/usr/bin/env python3
"""USGS NHD HU8 NHDFlowline route-measure (M) recipe helper.

Pure standard library. Never touches the network: curl (in discover.sh and
download.sh) fetches bytes, this module only parses what curl fetched.

Subcommands
  select           parse S3 ListObjectsV2 pages -> candidate list (discovery)
  finalize         parse fetched zip tails + local headers -> sources.tsv
  validate-member  check one downloaded ZIP local member (header, CRC, shp)
  build            inflate members, parse PolyLineZM, emit M arrays (LE f64)
  verify           independently re-derive and check every sample
"""
import argparse
import glob
import hashlib
import json
import math
import os
import re
import struct
import sys
import zlib

DATASET_ID = "usgs_nhd_hu8_flowline_route_measure_f64"
SERIES_ID = "nhd_flowline_route_measure_f64"
PREFIX = "StagedProducts/Hydrography/NHD/HU8/Shape/"
BASE_URL = "https://prd-tnm.s3.amazonaws.com/"
MEMBER_NAME = "Shape/NHDFlowline.shp"
PICKS_PER_REGION = 5
MIN_ZIP_BYTES = 1_500_000          # listing pre-filter (tiny island units)
MIN_SHP_BYTES = 400_000            # uncompressed NHDFlowline.shp floor
TAIL_BYTES = 8192
LATTICE = 8000.0
LATTICE_TOL = 1e-6
NODATA_M = -1e38
MAX_EXCLUDED_VERTEX_FRACTION = 0.01
MAX_ASCENDING_RECORD_FRACTION = 0.03   # records digitized against the measure direction
# Edition filter: the pinned set is the 2023-12/2024-01 HU8 shapefile edition.
# Zips re-staged later belong to a different production (the one instance met,
# 04130001 re-staged 2026-09-10, carries M on a 1e-5 decimal lattice instead
# of 1/8000); such a slot is dropped, not substituted.
EDITION_CUTOFF = "2025-01-01"
MIN_CHAINED_RECORD_FRACTION = 0.95
SOURCES_HEADER = [
    "hu8", "hu2", "key", "zip_size", "etag", "last_modified",
    "member_name", "local_header_offset", "data_offset", "compressed_size",
    "uncompressed_size", "crc32", "range_start", "range_end", "member_bytes",
]


# --------------------------------------------------------------------------
# discovery


def parse_listing(pages):
    rows = []
    for page in pages:
        text = open(page, encoding="utf-8").read()
        for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
            key = re.search(r"<Key>(.*?)</Key>", block).group(1)
            m = re.fullmatch(re.escape(PREFIX) + r"NHD_H_(\d{8})_HU8_Shape\.zip", key)
            if not m:
                continue
            size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
            etag = re.search(r"<ETag>(.*?)</ETag>", block).group(1)
            etag = etag.replace("&quot;", "").replace('"', "")
            lm = re.search(r"<LastModified>(.*?)</LastModified>", block).group(1)
            rows.append({"hu8": m.group(1), "key": key, "zip_size": size,
                         "etag": etag, "last_modified": lm})
    seen = {}
    for r in rows:
        if r["hu8"] in seen:
            raise SystemExit(f"duplicate key in listing: {r['key']}")
        seen[r["hu8"]] = r
    return [seen[k] for k in sorted(seen)]


def cmd_select(a):
    pages = sorted(glob.glob(os.path.join(a.list_dir, "page_*.xml")))
    if not pages:
        raise SystemExit("no listing pages")
    rows = parse_listing(pages)
    regions = {}
    for r in rows:
        regions.setdefault(r["hu8"][:2], []).append(r)
    out = []
    for hu2 in sorted(regions):
        elig = [r for r in regions[hu2] if r["zip_size"] >= MIN_ZIP_BYTES]
        n = len(elig)
        if n == 0:
            continue
        k = min(PICKS_PER_REGION, n)
        prim = sorted({int((i + 0.5) * n / k) for i in range(k)})
        for slot, j in enumerate(prim):
            # primary pick, then the next eligible key as the single alternate
            for rank, jj in enumerate((j, j + 1)):
                if jj < n and (rank == 0 or jj not in prim):
                    r = elig[jj]
                    out.append([hu2, str(slot), str(rank), r["hu8"], r["key"],
                                str(r["zip_size"]), r["etag"], r["last_modified"]])
    with open(a.out, "w") as f:
        f.write("hu2\tslot\trank\thu8\tkey\tzip_size\tetag\tlast_modified\n")
        for o in out:
            f.write("\t".join(o) + "\n")
    print(f"listing_zips={len(rows)} regions={len(regions)} candidates={len(out)}")


def parse_central_directory(tail, zip_size):
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        raise ValueError("no EOCD in tail")
    (_, _, _, _, n, cdsize, cdoff, _) = struct.unpack("<IHHHHIIH", tail[i:i + 22])
    tail_start = zip_size - len(tail)
    if cdoff + cdsize != tail_start + i or cdoff < tail_start:
        raise ValueError("central directory not inside tail")
    cd = tail[cdoff - tail_start: cdoff - tail_start + cdsize]
    p = 0
    entries = {}
    for _ in range(n):
        f = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        if f[0] != 0x02014B50:
            raise ValueError("bad central directory entry")
        nl, el, cl = f[10], f[11], f[12]
        name = cd[p + 46:p + 46 + nl].decode("utf-8")
        entries[name] = {"flags": f[3], "method": f[4], "crc32": f[7],
                         "compressed_size": f[8], "uncompressed_size": f[9],
                         "local_header_offset": f[16]}
        p += 46 + nl + el + cl
    return entries


def cmd_finalize(a):
    cands = [l.rstrip("\n").split("\t") for l in open(a.candidates)][1:]
    by_slot = {}
    for hu2, slot, rank, hu8, key, size, etag, lm in cands:
        by_slot.setdefault((hu2, int(slot)), []).append(
            dict(hu2=hu2, rank=int(rank), hu8=hu8, key=key, zip_size=int(size),
                 etag=etag, last_modified=lm))
    chosen = []
    report = []
    for (hu2, slot) in sorted(by_slot):
        pick = None
        for c in sorted(by_slot[(hu2, slot)], key=lambda c: c["rank"]):
            if c["last_modified"] >= EDITION_CUTOFF:
                report.append(f"{hu2}\t{slot}\t{c['rank']}\t{c['hu8']}\t-1\tskip-edition")
                break
            tail_path = os.path.join(a.tail_dir, c["hu8"] + ".tail")
            if not os.path.exists(tail_path):
                continue
            tail = open(tail_path, "rb").read()
            ents = parse_central_directory(tail, c["zip_size"])
            e = ents.get(MEMBER_NAME)
            ok = (e is not None and e["method"] == 8 and (e["flags"] & 0x9) == 0
                  and e["uncompressed_size"] >= MIN_SHP_BYTES)
            report.append(f"{hu2}\t{slot}\t{c['rank']}\t{c['hu8']}\t"
                          f"{e['uncompressed_size'] if e else -1}\t{'ok' if ok else 'skip'}")
            if ok:
                c.update(e)
                pick = c
                break
        if pick:
            chosen.append(pick)
    if a.need_local_headers:
        with open(a.need_local_headers, "w") as f:
            for c in chosen:
                f.write(f"{c['hu8']}\t{c['key']}\t{c['local_header_offset']}\t{c['etag']}\n")
        print(f"chosen={len(chosen)} (local headers needed)")
        print("\n".join(report))
        return
    rows = []
    for c in chosen:
        lh = open(os.path.join(a.tail_dir, c["hu8"] + ".lh"), "rb").read()
        sig, _, flags, meth, _, _, crc, cs, us, nl, el = struct.unpack("<IHHHHHIIIHH", lh[:30])
        name = lh[30:30 + nl].decode("utf-8")
        if sig != 0x04034B50 or name != MEMBER_NAME or meth != 8 or crc != c["crc32"] \
                or cs != c["compressed_size"] or us != c["uncompressed_size"]:
            raise SystemExit(f"local header mismatch for {c['hu8']}")
        data_off = c["local_header_offset"] + 30 + nl + el
        rs = c["local_header_offset"]
        re_ = data_off + c["compressed_size"] - 1
        rows.append([c["hu8"], c["hu2"], c["key"], str(c["zip_size"]), c["etag"],
                     c["last_modified"], MEMBER_NAME, str(c["local_header_offset"]),
                     str(data_off), str(c["compressed_size"]), str(c["uncompressed_size"]),
                     "%08x" % c["crc32"], str(rs), str(re_), str(re_ - rs + 1)])
    with open(a.out, "w") as f:
        f.write("\t".join(SOURCES_HEADER) + "\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
    tot = sum(int(r[-1]) for r in rows)
    print(f"sources={len(rows)} member_bytes={tot} regions={len({r[1] for r in rows})}")
    print("\n".join(report))


def read_sources(path):
    lines = [l.rstrip("\n").split("\t") for l in open(path) if l.strip()]
    if lines[0] != SOURCES_HEADER:
        raise SystemExit("unexpected sources.tsv header")
    out = []
    for l in lines[1:]:
        d = dict(zip(SOURCES_HEADER, l))
        for k in ("zip_size", "local_header_offset", "data_offset", "compressed_size",
                  "uncompressed_size", "range_start", "range_end", "member_bytes"):
            d[k] = int(d[k])
        d["crc32"] = int(d["crc32"], 16)
        out.append(d)
    return out


# --------------------------------------------------------------------------
# member + shapefile decoding (build path)


def inflate_member(path, src):
    blob = open(path, "rb").read()
    if len(blob) != src["member_bytes"]:
        raise ValueError(f"member size {len(blob)} != {src['member_bytes']}")
    sig, _, flags, meth, _, _, crc, cs, us, nl, el = struct.unpack("<IHHHHHIIIHH", blob[:30])
    if sig != 0x04034B50 or meth != 8 or flags & 0x9:
        raise ValueError("bad local header")
    if blob[30:30 + nl].decode("utf-8") != MEMBER_NAME:
        raise ValueError("unexpected member name")
    hdr_len = 30 + nl + el
    if src["local_header_offset"] + hdr_len != src["data_offset"]:
        raise ValueError("data offset mismatch")
    if (crc, cs, us) != (src["crc32"], src["compressed_size"], src["uncompressed_size"]):
        raise ValueError("local header crc/size mismatch")
    d = zlib.decompressobj(-15)
    raw = d.decompress(blob[hdr_len:]) + d.flush()
    if not d.eof or d.unused_data:
        raise ValueError("deflate stream not cleanly terminated")
    if len(raw) != us:
        raise ValueError("inflated size mismatch")
    if zlib.crc32(raw) & 0xFFFFFFFF != crc:
        raise ValueError("CRC32 mismatch")
    return raw


def shp_header_check(raw):
    fc, = struct.unpack(">i", raw[0:4])
    flen, = struct.unpack(">i", raw[24:28])
    ver, st = struct.unpack("<ii", raw[28:36])
    if fc != 9994 or ver != 1000 or flen * 2 != len(raw):
        raise ValueError("bad shapefile main header")
    if st != 13:
        raise ValueError(f"shape type {st} != 13 (PolyLineZ)")


def iter_polylinez(raw):
    """Yield (record_number, shape_type, n_points, m_tuple_or_None)."""
    shp_header_check(raw)
    p = 100
    end = len(raw)
    while p < end:
        if p + 8 > end:
            raise ValueError("truncated record header")
        rn, cl = struct.unpack(">ii", raw[p:p + 8])
        c0 = p + 8
        c1 = c0 + 2 * cl
        if c1 > end or cl < 2:
            raise ValueError("record overruns file")
        st, = struct.unpack("<i", raw[c0:c0 + 4])
        if st == 0:
            yield rn, 0, 0, None
            p = c1
            continue
        if st != 13:
            raise ValueError(f"record {rn}: shape type {st}")
        npart, npt = struct.unpack("<ii", raw[c0 + 36:c0 + 44])
        if npart < 1 or npt < 2:
            raise ValueError(f"record {rn}: degenerate polyline")
        q = c0 + 44 + 4 * npart + 16 * npt + 16 + 8 * npt   # parts, XY, Z range, Z
        if q > c1:
            raise ValueError(f"record {rn}: content too short for Z block")
        if q == c1:
            yield rn, 13, npt, None                          # no M block
        elif q + 16 + 8 * npt == c1:
            m = struct.unpack_from("<%dd" % npt, raw, q + 16)
            yield rn, 13, npt, m
        else:
            raise ValueError(f"record {rn}: unexpected content length")
        p = c1


def on_lattice(v):
    return abs(v - round(v * LATTICE) / LATTICE) <= LATTICE_TOL


def f32_exact(v):
    return struct.unpack("<f", struct.pack("<f", v))[0] == v


def extract_m(raw):
    """Apply the missing-value policy and return (values, stats)."""
    vals = []
    st = dict(records=0, null_records=0, no_m_records=0, nodata_m_records=0,
              kept_records=0, excluded_vertices=0, full_reach_records=0,
              ascending_records=0)
    for rn, stype, npt, m in iter_polylinez(raw):
        st["records"] += 1
        if stype == 0:
            st["null_records"] += 1
            continue
        if m is None:
            st["no_m_records"] += 1
            st["excluded_vertices"] += npt
            continue
        if any((not math.isfinite(v)) or v < NODATA_M for v in m):
            st["nodata_m_records"] += 1
            st["excluded_vertices"] += npt
            continue
        for v in m:
            if not (0.0 <= v <= 100.0) or not on_lattice(v):
                raise ValueError(f"record {rn}: M {v!r} off range/lattice")
        up = any(m[i] > m[i - 1] for i in range(1, npt))
        down = any(m[i] < m[i - 1] for i in range(1, npt))
        if up and down:
            raise ValueError(f"record {rn}: M not monotone along the flowline")
        if up:
            st["ascending_records"] += 1
        if m[0] == 100.0 and m[-1] == 0.0:
            st["full_reach_records"] += 1
        st["kept_records"] += 1
        vals.extend(m)
    total = len(vals) + st["excluded_vertices"]
    if total == 0 or st["excluded_vertices"] > MAX_EXCLUDED_VERTEX_FRACTION * total:
        raise ValueError(f"too many excluded vertices: {st}")
    if st["ascending_records"] > MAX_ASCENDING_RECORD_FRACTION * st["kept_records"]:
        raise ValueError(f"too many ascending records: {st}")
    return vals, st


def sample_quality(vals):
    n = len(vals)
    distinct = len(set(vals))
    f32 = sum(1 for v in vals if f32_exact(v))
    ints = sum(1 for v in vals if v == math.floor(v))
    return dict(value_count=n, distinct=distinct, f32_exact_fraction=f32 / n,
                integer_fraction=ints / n)


def quality_reject(q):
    if q["value_count"] < 1000:
        return "fewer than 1000 values"
    if q["distinct"] < 100:
        return "fewer than 100 distinct values"
    if q["f32_exact_fraction"] > 0.5:
        return "values mostly float32-exact"
    if q["integer_fraction"] > 0.5:
        return "values mostly integer"
    return None


def setup_paths(a):
    root = os.path.join(a.repo_root, a.data_dir)
    return dict(
        root=root,
        members=os.path.join(root, "downloads", DATASET_ID, "members"),
        samples=os.path.join(root, "samples", DATASET_ID, SERIES_ID),
        index=os.path.join(root, "index", DATASET_ID),
        filtered=os.path.join(root, "filtered", DATASET_ID),
    )


def member_path(paths, src):
    return os.path.join(paths["members"], f"NHD_H_{src['hu8']}_NHDFlowline.shp.zipmember")


def cmd_validate_member(a):
    src = [s for s in read_sources(a.sources) if s["hu8"] == a.hu8]
    if len(src) != 1:
        raise SystemExit(f"hu8 {a.hu8} not in sources")
    raw = inflate_member(a.path, src[0])
    shp_header_check(raw)
    print(f"member_ok hu8={a.hu8} inflated={len(raw)} crc32={src[0]['crc32']:08x}")


def cmd_build(a):
    paths = setup_paths(a)
    sources = read_sources(a.sources)
    os.makedirs(paths["samples"], exist_ok=True)
    os.makedirs(paths["index"], exist_ok=True)
    os.makedirs(paths["filtered"], exist_ok=True)
    for old in glob.glob(os.path.join(paths["samples"], "*.bin")):
        os.remove(old)
    index_rows = []
    stats_rows = []
    for src in sources:
        raw = inflate_member(member_path(paths, src), src)
        vals, st = extract_m(raw)
        q = sample_quality(vals)
        why = quality_reject(q)
        if why:
            raise SystemExit(f"sample {src['hu8']} rejected: {why}")
        data = struct.pack("<%dd" % len(vals), *vals)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"nhd_h_{src['hu8']}_flowline_m.bin")
        with open(os.path.join(paths["root"], rel), "wb") as f:
            f.write(data)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(data), "value_count": len(vals),
            "min": min(vals), "max": max(vals),
            "sha256": hashlib.sha256(data).hexdigest(),
            "hu8": src["hu8"], "hu2": src["hu2"], "source_key": src["key"],
            "source_etag": src["etag"], "source_member_crc32": "%08x" % src["crc32"],
            "records": st["records"], "kept_records": st["kept_records"],
            "null_records": st["null_records"], "no_m_records": st["no_m_records"],
            "nodata_m_records": st["nodata_m_records"],
            "excluded_vertices": st["excluded_vertices"],
            "full_reach_records": st["full_reach_records"],
            "ascending_records": st["ascending_records"],
            "distinct_values": q["distinct"],
            "f32_exact_fraction": round(q["f32_exact_fraction"], 6),
        }
        index_rows.append(row)
        stats_rows.append({k: row[k] for k in ("hu8", "value_count", "records", "kept_records",
                                                 "excluded_vertices", "full_reach_records",
                                                 "ascending_records", "distinct_values", "f32_exact_fraction")})
        print(f"sample hu8={src['hu8']} values={len(vals)} records={st['records']} "
              f"excluded_vertices={st['excluded_vertices']} f32_exact={q['f32_exact_fraction']:.4f}")
    with open(os.path.join(paths["index"], "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    vc = sorted(r["value_count"] for r in index_rows)
    summary = {
        "samples": len(index_rows), "values": sum(vc),
        "bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "median_values": vc[len(vc) // 2], "min_values": vc[0], "max_values": vc[-1],
        "regions": len({r["hu2"] for r in index_rows}),
        "excluded_vertices": sum(r["excluded_vertices"] for r in index_rows),
        "ascending_records": sum(r["ascending_records"] for r in index_rows),
        "kept_records": sum(r["kept_records"] for r in index_rows),
        "per_sample": stats_rows,
    }
    with open(os.path.join(paths["filtered"], "build_summary.json"), "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    print("build_summary " + json.dumps({k: v for k, v in summary.items() if k != "per_sample"}))


# --------------------------------------------------------------------------
# verify: independent re-derivation (zipfile-free, record walk via offsets)


def verify_member_m(path, src):
    blob = open(path, "rb").read()
    nl, el = struct.unpack_from("<HH", blob, 26)
    comp = blob[30 + nl + el:]
    if len(comp) != src["compressed_size"]:
        raise ValueError("compressed payload length mismatch")
    raw = zlib.decompress(comp, -15)
    if zlib.crc32(raw) & 0xFFFFFFFF != src["crc32"]:
        raise ValueError("CRC32 mismatch")
    if struct.unpack_from("<i", raw, 32)[0] != 13:
        raise ValueError("shape type is not PolyLineZ")
    out = []
    records = []
    excluded = 0
    off = 100
    while off < len(raw):
        clen = struct.unpack_from(">i", raw, off + 4)[0] * 2
        body = memoryview(raw)[off + 8: off + 8 + clen]
        off += 8 + clen
        if struct.unpack_from("<i", body, 0)[0] == 0:
            continue
        nparts = struct.unpack_from("<i", body, 36)[0]
        npts = struct.unpack_from("<i", body, 40)[0]
        mstart = 44 + 4 * nparts + 24 * npts + 16 + 16
        if clen < mstart + 8 * npts:
            excluded += npts
            continue
        m = list(struct.unpack_from("<%dd" % npts, body, mstart))
        if min(m) < NODATA_M or any(x != x for x in m):
            excluded += npts
            continue
        records.append((len(out), npts))
        out.extend(m)
    return out, records, excluded


def cmd_verify(a):
    paths = setup_paths(a)
    sources = read_sources(a.sources)
    idx_path = os.path.join(paths["index"], "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path)]
    if len(rows) != len(sources):
        raise SystemExit(f"index rows {len(rows)} != sources {len(sources)}")
    on_disk = sorted(glob.glob(os.path.join(paths["samples"], "*.bin")))
    if len(on_disk) != len(rows):
        raise SystemExit("sample file count mismatch")
    seen_hash = set()
    total_vals = total_bytes = 0
    counts = []
    chain_min = 1.0
    for src, row in zip(sources, rows):
        if row["hu8"] != src["hu8"] or row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            raise SystemExit(f"index/source order mismatch at {src['hu8']}")
        for k, v in (("numeric_kind", "float"), ("bit_width", 64), ("endianness", "little"),
                     ("element_size_bytes", 8), ("float_format", "ieee754")):
            if row[k] != v:
                raise SystemExit(f"{src['hu8']}: index field {k}={row[k]!r}")
        exp, records, excluded = verify_member_m(member_path(paths, src), src)
        data = open(os.path.join(paths["root"], row["sample_path"]), "rb").read()
        n = len(data) // 8
        if len(data) % 8 or n != len(exp) or n != row["value_count"] or len(data) != row["sample_size_bytes"]:
            raise SystemExit(f"{src['hu8']}: size mismatch")
        got = struct.unpack("<%dd" % n, data)
        if list(got) != exp:
            raise SystemExit(f"{src['hu8']}: sample differs from re-derived M array")
        if excluded != row["excluded_vertices"] or excluded > MAX_EXCLUDED_VERTEX_FRACTION * (n + excluded):
            raise SystemExit(f"{src['hu8']}: excluded-vertex policy mismatch")
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise SystemExit(f"{src['hu8']}: sha256 mismatch")
        if min(got) != row["min"] or max(got) != row["max"] or min(got) < 0.0 or max(got) > 100.0:
            raise SystemExit(f"{src['hu8']}: range/min/max mismatch")
        k_off = sum(1 for v in got if abs(v * LATTICE - round(v * LATTICE)) > LATTICE_TOL * LATTICE)
        if k_off:
            raise SystemExit(f"{src['hu8']}: {k_off} values off the 1/8000 lattice")
        asc = 0
        for start, cnt in records:
            seg = got[start:start + cnt]
            diffs = [seg[i + 1] - seg[i] for i in range(cnt - 1)]
            if max(diffs) > 0 and min(diffs) < 0:
                raise SystemExit(f"{src['hu8']}: non-monotone record at value {start}")
            asc += max(diffs) > 0
        if asc != row["ascending_records"] or asc > MAX_ASCENDING_RECORD_FRACTION * len(records):
            raise SystemExit(f"{src['hu8']}: ascending-record policy mismatch ({asc}/{len(records)})")
        full = sum(1 for s, c in records if got[s] == 100.0 and got[s + c - 1] == 0.0)
        if full != row["full_reach_records"]:
            raise SystemExit(f"{src['hu8']}: full-reach count mismatch ({full}/{len(records)})")
        # Reach-endpoint chaining: reaches split into several flowline features
        # carry partial ranges; each record's high end must be 100 or another
        # record's low end, and its low end 0 or another record's high end.
        his = [max(got[s], got[s + c - 1]) for s, c in records]
        los = [min(got[s], got[s + c - 1]) for s, c in records]
        his_set, los_set = set(his), set(los)
        chained = sum(1 for h, l in zip(his, los)
                      if (h == 100.0 or h in los_set) and (l == 0.0 or l in his_set))
        if chained < MIN_CHAINED_RECORD_FRACTION * len(records):
            raise SystemExit(f"{src['hu8']}: implausible reach-endpoint structure "
                             f"(chained {chained}/{len(records)})")
        chain_min = min(chain_min, chained / len(records))
        distinct = len(set(got))
        f32 = sum(1 for v in got if struct.unpack("<f", struct.pack("<f", v))[0] == v) / n
        ints = sum(1 for v in got if v == int(v)) / n
        if n < 1000 or distinct < 100 or f32 > 0.5 or ints > 0.5 or min(got) == max(got):
            raise SystemExit(f"{src['hu8']}: degenerate sample n={n} distinct={distinct} f32={f32} int={ints}")
        if row["sha256"] in seen_hash:
            raise SystemExit(f"{src['hu8']}: duplicate sample")
        seen_hash.add(row["sha256"])
        total_vals += n
        total_bytes += len(data)
        counts.append(n)
    counts.sort()
    median = counts[len(counts) // 2]
    if total_vals < 10000 or median < 1000:
        raise SystemExit("acceptance floor not met")
    if a.expect_samples is not None and len(rows) != a.expect_samples:
        raise SystemExit(f"sample count {len(rows)} != manifest {a.expect_samples}")
    if a.expect_bytes is not None and total_bytes != a.expect_bytes:
        raise SystemExit(f"total bytes {total_bytes} != manifest {a.expect_bytes}")
    print(f"verify_ok samples={len(rows)} values={total_vals} bytes={total_bytes} "
          f"median_values={median} regions={len({r['hu2'] for r in rows})} "
          f"min_chained_fraction={chain_min:.4f}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select"); s.add_argument("--list-dir", required=True); s.add_argument("--out", required=True)
    s = sub.add_parser("finalize"); s.add_argument("--candidates", required=True)
    s.add_argument("--tail-dir", required=True); s.add_argument("--out")
    s.add_argument("--need-local-headers")
    s = sub.add_parser("validate-member"); s.add_argument("--sources", required=True)
    s.add_argument("--hu8", required=True); s.add_argument("--path", required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True); s.add_argument("--data-dir", required=True)
        s.add_argument("--sources", required=True)
        if name == "verify":
            s.add_argument("--expect-samples", type=int); s.add_argument("--expect-bytes", type=int)
    a = ap.parse_args()
    {"select": cmd_select, "finalize": cmd_finalize, "validate-member": cmd_validate_member,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
