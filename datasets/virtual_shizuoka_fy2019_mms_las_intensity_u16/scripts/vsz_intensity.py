#!/usr/bin/env python3
"""Virtual Shizuoka FY2019 MMS Ground tiles (zip-wrapped LAS 1.2 PDRF 3) -> uint16 intensity.

Subcommands
  check   validate one downloaded zip (size, recomputed S3 multipart ETag,
          single deflated <tile>.las member with the pinned CRC-32 and size,
          LAS 1.2 / PDRF 3 / 34-byte records / pinned point count, full
          inflate with CRC check); used by download.sh
  build   stream every pinned zip through zipfile and write the LAS Intensity
          field (PDRF 3 record offset 12, '<H') of every point, in stored
          point order, as one raw little-endian uint16 sample per tile
  verify  independently re-inflate every zip with raw zlib (not zipfile),
          re-extract Intensity with struct.iter_unpack (not byte slicing),
          byte-compare against the samples and check the index, the manifest,
          regime guards, degeneracy, floors and the 1 GB cap

Pure standard library. No values are dropped, imputed, reordered or rescaled.
"""
import argparse
import array
import collections
import hashlib
import json
import math
import multiprocessing
import os
import struct
import sys
import time
import zipfile
import zlib

DATASET_ID = "virtual_shizuoka_fy2019_mms_las_intensity_u16"
SERIES_ID = "mms_intensity_u16"
EXPECTED_TILES = 30
RLEN = 34
INTENSITY_OFFSET = 12
PART_SIZE = 16 * 1024 * 1024  # S3 multipart part size (all 1,564 multipart ETags in 2019/MMS agree)
CHUNK_RECORDS = 1 << 16
# Regime guards. FY2019 MMS intensity spans ~0..32k (rare saturation up to
# 65535) with ~1,000-1,900 distinct levels even in 70k-point prefixes. The
# FY2021 MMS sensor writes 8-bit values x255 (all on the lattice); a tile from
# that or another regime, or a degenerate tile, fails these guards.
MIN_DISTINCT = 500
MIN_MAX_VALUE = 10000
MAX_LATTICE_SHARE = 0.5      # share of nonzero values that are multiples of 255 or 256
MAX_ZERO_SHARE = 0.6         # zeros are native (kept) but a mostly-zero tile is broken
MAX_NONZERO_TOP_SHARE = 0.05  # no single nonzero level may dominate


def read_sources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, line.split("\t"))) for line in lines[1:] if line.strip()]
    for r in rows:
        for k in ("size_bytes", "las_bytes", "offset_to_point_data", "header_point_count"):
            r[k] = int(r[k])
        r["sha256"] = "" if r.get("sha256", "-") in ("", "-") else r["sha256"]
        r["sample_name"] = r["tile"] + ".bin"
    if len(rows) != EXPECTED_TILES or len({r["tile"] for r in rows}) != EXPECTED_TILES:
        raise SystemExit(f"sources.tsv must list {EXPECTED_TILES} distinct tiles, got {len(rows)}")
    return rows


def paths(root):
    return {
        "zips": os.path.join(root, "downloads", DATASET_ID, "tiles"),
        "samples": os.path.join(root, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(root, "index", DATASET_ID),
        "filtered": os.path.join(root, "filtered", DATASET_ID),
    }


def s3_etag(path, multipart):
    """S3 ETag: plain MD5, or MD5 of the concatenated per-part MD5s + '-<parts>'."""
    whole = hashlib.md5()
    digests = []
    with open(path, "rb") as f:
        while True:
            block = f.read(PART_SIZE)
            if not block:
                break
            if multipart:
                digests.append(hashlib.md5(block).digest())
            else:
                whole.update(block)
    if not multipart:
        return whole.hexdigest()
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


def parse_las_header(h, row):
    problems = []
    if h[:4] != b"LASF":
        problems.append("signature is not LASF")
        return problems
    if (h[24], h[25]) != (1, 2):
        problems.append(f"LAS version {h[24]}.{h[25]}")
    opd, = struct.unpack_from("<I", h, 96)
    pf, rl, npts = struct.unpack_from("<BHI", h, 104)
    if pf != 3 or rl != RLEN:
        problems.append(f"layout pf{pf} rl{rl}")
    if opd != row["offset_to_point_data"]:
        problems.append(f"offset_to_point_data {opd} != pinned {row['offset_to_point_data']}")
    if npts != row["header_point_count"]:
        problems.append(f"point count {npts} != pinned {row['header_point_count']}")
    if row["las_bytes"] - opd != npts * RLEN:
        problems.append(f"member size {row['las_bytes']} - {opd} != {npts} * {RLEN}")
    return problems


def open_member(path, row):
    """zipfile view of the single <tile>.las member, after structural checks."""
    zf = zipfile.ZipFile(path)
    infos = zf.infolist()
    problems = []
    if len(infos) != 1:
        problems.append(f"{len(infos)} zip members")
    info = infos[0]
    if info.filename != row["tile"] + ".las" or info.compress_type != zipfile.ZIP_DEFLATED:
        problems.append(f"member {info.filename} method {info.compress_type}")
    if info.file_size != row["las_bytes"] or f"{info.CRC:08x}" != row["zip_crc32"]:
        problems.append(f"member size/crc {info.file_size}/{info.CRC:08x} != pinned {row['las_bytes']}/{row['zip_crc32']}")
    if problems:
        raise ValueError("; ".join(problems))
    return zf, info


def cmd_check(a):
    rows = {r["tile"]: r for r in read_sources(a.sources)}
    row = rows[a.tile]
    path = a.path
    problems = []
    size = os.path.getsize(path)
    if size != row["size_bytes"]:
        problems.append(f"size {size} != pinned {row['size_bytes']}")
    else:
        etag = s3_etag(path, "-" in row["etag"])
        if etag != row["etag"]:
            problems.append(f"S3 ETag {etag} != pinned {row['etag']}")
    if not problems:
        try:
            zf, info = open_member(path, row)
            with zf, zf.open(info) as m:
                problems += parse_las_header(m.read(row["offset_to_point_data"]), row)
                left = info.file_size - row["offset_to_point_data"]
                while True:  # full inflate; zipfile raises BadZipFile on CRC mismatch at EOF
                    b = m.read(8 << 20)
                    if not b:
                        break
                    left -= len(b)
                if left != 0:
                    problems.append(f"inflated length off by {left}")
        except (zipfile.BadZipFile, ValueError, EOFError, zlib.error) as e:
            problems.append(f"zip/LAS error: {e}")
    if problems:
        print(f"INVALID {a.tile}: " + "; ".join(problems), file=sys.stderr)
        return 1
    print(f"valid {a.tile} points={row['header_point_count']} etag={row['etag']}")
    return 0


def intensity_stats(hist, n):
    nonzero = n - hist.get(0, 0)
    lattice = sum(c for v, c in hist.items() if v and (v % 255 == 0 or v % 256 == 0))
    top_nonzero = max((c for v, c in hist.items() if v), default=0)
    ent = -sum(c / n * math.log2(c / n) for c in hist.values())
    return {
        "value_count": n,
        "min": min(hist),
        "max": max(hist),
        "distinct": len(hist),
        "zero_share": round(hist.get(0, 0) / n, 6),
        "n65535": hist.get(65535, 0),
        "lattice_share_nonzero": round(lattice / nonzero, 6) if nonzero else 1.0,
        "top_nonzero_share": round(top_nonzero / n, 6),
        "mode_share": round(max(hist.values()) / n, 6),
        "entropy_bits": round(ent, 4),
    }


def regime_problems(st):
    p = []
    if st["distinct"] < MIN_DISTINCT:
        p.append(f"distinct {st['distinct']} < {MIN_DISTINCT}")
    if st["max"] < MIN_MAX_VALUE:
        p.append(f"max {st['max']} < {MIN_MAX_VALUE}")
    if st["lattice_share_nonzero"] > MAX_LATTICE_SHARE:
        p.append(f"x255/x256 lattice share {st['lattice_share_nonzero']} > {MAX_LATTICE_SHARE}")
    if st["zero_share"] > MAX_ZERO_SHARE:
        p.append(f"zero share {st['zero_share']} > {MAX_ZERO_SHARE}")
    if st["top_nonzero_share"] > MAX_NONZERO_TOP_SHARE:
        p.append(f"top nonzero level share {st['top_nonzero_share']} > {MAX_NONZERO_TOP_SHARE}")
    return p


def build_tile(job):
    row, zdir, sdir = job
    t0 = time.time()
    path = os.path.join(zdir, row["tile"] + ".zip")
    out = os.path.join(sdir, row["sample_name"])
    zf, info = open_member(path, row)
    hist = collections.Counter()
    sha = hashlib.sha256()
    n = 0
    with zf, zf.open(info) as m, open(out + ".part", "wb") as w:
        problems = parse_las_header(m.read(row["offset_to_point_data"]), row)
        if problems:
            raise SystemExit(f"{row['tile']}: " + "; ".join(problems))
        want = row["header_point_count"]
        while n < want:
            k = min(CHUNK_RECORDS, want - n)
            buf = m.read(k * RLEN)
            if len(buf) != k * RLEN:
                raise SystemExit(f"{row['tile']}: truncated point data at record {n}")
            pair = bytearray(2 * k)
            pair[0::2] = buf[INTENSITY_OFFSET::RLEN]       # low byte
            pair[1::2] = buf[INTENSITY_OFFSET + 1::RLEN]   # high byte
            vals = array.array("H")
            vals.frombytes(bytes(pair))
            if sys.byteorder != "little":
                vals.byteswap()
            hist.update(vals)
            w.write(pair)
            sha.update(pair)
            n += k
        if m.read(1):
            raise SystemExit(f"{row['tile']}: trailing bytes after {want} records")
    st = intensity_stats(hist, n)
    bad = regime_problems(st)
    if bad:
        os.remove(out + ".part")
        raise SystemExit(f"{row['tile']}: regime guard failed: " + "; ".join(bad))
    os.replace(out + ".part", out)
    st.update(tile=row["tile"], sample_sha256=sha.hexdigest(), seconds=round(time.time() - t0, 1))
    return st


def index_row(row, st, root):
    sample_path = os.path.join("samples", DATASET_ID, SERIES_ID, row["sample_name"])
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_path,
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": 2 * st["value_count"],
        "value_count": st["value_count"],
        "tile": row["tile"],
        "source_key": row["key"],
        "source_url": row["url"],
        "source_zip_bytes": row["size_bytes"],
        "source_etag": row["etag"],
        "las_software": row["las_software"],
        "min": st["min"],
        "max": st["max"],
        "distinct": st["distinct"],
        "zero_share": st["zero_share"],
        "n65535": st["n65535"],
        "sha256": st["sample_sha256"],
    }


def jobs_count(j):
    return j if j > 0 else max(1, min(8, (os.cpu_count() or 2) // 2))


def cmd_build(a):
    rows = read_sources(a.sources)
    p = paths(a.data_root)
    os.makedirs(p["samples"], exist_ok=True)
    os.makedirs(p["index"], exist_ok=True)
    os.makedirs(p["filtered"], exist_ok=True)
    keep = {r["sample_name"] for r in rows}
    for name in os.listdir(p["samples"]):
        if name not in keep:
            os.remove(os.path.join(p["samples"], name))
    for r in rows:
        if not os.path.isfile(os.path.join(p["zips"], r["tile"] + ".zip")):
            raise SystemExit(f"missing download {r['tile']}.zip; run download.sh first")
    jobs = [(r, p["zips"], p["samples"]) for r in rows]
    with multiprocessing.Pool(jobs_count(a.jobs)) as pool:
        stats = pool.map(build_tile, jobs, chunksize=1)
    idx_rows = []
    for r, st in zip(rows, stats):
        print(f"{r['tile']} n={st['value_count']} min={st['min']} max={st['max']} distinct={st['distinct']} "
              f"zero={st['zero_share']} n65535={st['n65535']} lattice={st['lattice_share_nonzero']} "
              f"H0={st['entropy_bits']} t={st['seconds']}s", flush=True)
        idx_rows.append(index_row(r, st, a.data_root))
    tmp = os.path.join(p["index"], "samples.jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for ir in idx_rows:
            f.write(json.dumps(ir, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(p["index"], "samples.jsonl"))
    total = sum(s["value_count"] for s in stats)
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "tiles": len(stats), "total_values": total,
               "total_bytes": 2 * total, "per_tile": stats}
    with open(os.path.join(p["filtered"], "ingest_stats.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    print(f"build summary tiles={len(stats)} values={total} bytes={2 * total}")
    return 0


def iter_intensity_rawzlib(path, row):
    """Independent path: parse the local file header by hand, raw-inflate with
    zlib, check CRC-32 and length, yield Intensity tuples via struct.iter_unpack."""
    rec = struct.Struct("<12xH20x")
    with open(path, "rb") as f:
        lh = f.read(30)
        if lh[:4] != b"PK\x03\x04":
            raise SystemExit(f"{row['tile']}: no local file header")
        flag, meth = struct.unpack_from("<HH", lh, 6)
        nl, el = struct.unpack_from("<HH", lh, 26)
        name = f.read(nl).decode()
        f.read(el)
        if meth != 8 or name != row["tile"] + ".las":
            raise SystemExit(f"{row['tile']}: local header method {meth} name {name}")
        d = zlib.decompressobj(-15)
        crc = 0
        total = 0
        head = b""
        carry = b""
        skip = row["offset_to_point_data"]
        while not d.eof:
            comp = f.read(4 << 20)
            if not comp:
                raise SystemExit(f"{row['tile']}: deflate stream truncated")
            out = d.decompress(comp)
            crc = zlib.crc32(out, crc)
            total += len(out)
            if skip:
                take = min(skip, len(out))
                head += out[:take]
                out = out[take:]
                skip -= take
                if not skip:
                    problems = parse_las_header(head, row)
                    if problems:
                        raise SystemExit(f"{row['tile']}: " + "; ".join(problems))
            buf = carry + out
            cut = len(buf) - len(buf) % RLEN
            carry = buf[cut:]
            if cut:
                yield [v for (v,) in rec.iter_unpack(buf[:cut])]
        if carry or total != row["las_bytes"] or f"{crc & 0xffffffff:08x}" != row["zip_crc32"]:
            raise SystemExit(f"{row['tile']}: inflated length/CRC mismatch ({total}, {crc & 0xffffffff:08x})")


def verify_tile(job):
    row, zdir, sdir = job
    path = os.path.join(zdir, row["tile"] + ".zip")
    sample = os.path.join(sdir, row["sample_name"])
    hist = collections.Counter()
    sha = hashlib.sha256()
    n = 0
    with open(sample, "rb") as s:
        for vals in iter_intensity_rawzlib(path, row):
            got = s.read(2 * len(vals))
            exp = struct.pack(f"<{len(vals)}H", *vals)
            if got != exp:
                raise SystemExit(f"{row['tile']}: sample bytes differ near record {n}")
            sha.update(got)
            hist.update(vals)
            n += len(vals)
        if s.read(1):
            raise SystemExit(f"{row['tile']}: sample longer than source")
    if n != row["header_point_count"]:
        raise SystemExit(f"{row['tile']}: {n} records != header {row['header_point_count']}")
    st = intensity_stats(hist, n)
    st.update(tile=row["tile"], sample_sha256=sha.hexdigest())
    return st


def cmd_verify(a):
    import tomllib
    rows = read_sources(a.sources)
    p = paths(a.data_root)
    manifest = tomllib.loads(open(a.manifest, encoding="utf-8").read())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID and s.get("role") == "primary"]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    s = series[0]
    for key, want in (("numeric_kind", "uint"), ("bit_width", 16), ("endianness", "little"),
                      ("output_path", f"samples/{DATASET_ID}/{SERIES_ID}/")):
        if s.get(key) != want:
            raise SystemExit(f"manifest {key}={s.get(key)!r}, expected {want!r}")
    names = sorted(os.listdir(p["samples"]))
    if names != sorted(r["sample_name"] for r in rows):
        raise SystemExit(f"sample directory holds {len(names)} files, not exactly the {len(rows)} pinned tiles")
    idx = [json.loads(line) for line in open(os.path.join(p["index"], "samples.jsonl"), encoding="utf-8")]
    if len(idx) != len(rows):
        raise SystemExit(f"index has {len(idx)} rows, expected {len(rows)}")
    jobs = [(r, p["zips"], p["samples"]) for r in rows]
    with multiprocessing.Pool(jobs_count(a.jobs)) as pool:
        stats = pool.map(verify_tile, jobs, chunksize=1)
    seen_sha = set()
    for r, st, ir in zip(rows, stats, idx):
        exp = index_row(r, st, a.data_root)
        for k, v in exp.items():
            if ir.get(k) != v:
                raise SystemExit(f"{r['tile']}: index field {k}={ir.get(k)!r}, recomputed {v!r}")
        size = os.path.getsize(os.path.join(a.data_root, ir["sample_path"]))
        if size != ir["sample_size_bytes"] or size != 2 * ir["value_count"]:
            raise SystemExit(f"{r['tile']}: file size {size} inconsistent with index")
        bad = regime_problems(st)
        if st["distinct"] < 2 or st["min"] == st["max"]:
            bad.append("constant sample")
        if st["mode_share"] >= 0.8:
            bad.append(f"mode share {st['mode_share']} >= 0.8")
        if bad:
            raise SystemExit(f"{r['tile']}: " + "; ".join(bad))
        if st["sample_sha256"] in seen_sha:
            raise SystemExit(f"{r['tile']}: duplicate sample content")
        seen_sha.add(st["sample_sha256"])
        print(f"ok {r['tile']} n={st['value_count']} min={st['min']} max={st['max']} distinct={st['distinct']} "
              f"zero={st['zero_share']} n65535={st['n65535']} lattice={st['lattice_share_nonzero']} "
              f"mode={st['mode_share']} H0={st['entropy_bits']}", flush=True)
    counts = sorted(st["value_count"] for st in stats)
    total = sum(counts)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if s["sample_count"] != len(stats) or s["total_size_bytes"] != 2 * total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                         f"!= realized {len(stats)}/{2 * total}")
    if total < 10_000 or median < 1_000 or 2 * total > 1_000_000_000:
        raise SystemExit(f"floor/cap violated: values={total} median={median} bytes={2 * total}")
    print(f"verify summary tiles={len(stats)} values={total} bytes={2 * total} median_values={median}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--sources", required=True)
    c.add_argument("tile")
    c.add_argument("path")
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--sources", required=True)
        b.add_argument("--data-root", required=True)
        b.add_argument("--jobs", type=int, default=0)
        if name == "verify":
            b.add_argument("--manifest", required=True)
    a = ap.parse_args()
    return {"check": cmd_check, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
