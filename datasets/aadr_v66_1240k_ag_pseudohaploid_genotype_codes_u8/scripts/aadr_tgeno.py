#!/usr/bin/env python3
"""AADR v66.p1 1240K TGENO (transposed packed EIGENSTRAT) helper, pure stdlib.

Subcommands
  metadata  validate the Dataverse version JSON, md5sum list, .ind and .anno
  plan      deterministic selection of 400 '.AG' individuals -> plan.tsv
  header    validate the 48-byte TGENO header (magic, nind, nsnp, .ind hash)
  check     validate one downloaded 308,254-byte individual record
  selftest  synthetic round-trip of the packing, header and offset logic
  build     unpack records -> uint8 samples + samples.jsonl
  verify    independently re-derive selection, re-pack samples, re-check stats

File layout (v66.p1_1240K.aadr.patch.PUB.geno, 7,117,276,654 bytes):
  bytes 0..47        ASCII header 'TGENO <nind> <nsnp> <indhash> <snphash>' + NUL pad
  record i (0-based) bytes 48 + i*RLEN .. 48 + (i+1)*RLEN - 1, RLEN = ceil(nsnp/4)
  each byte holds 4 genotype codes MSB-first: (b>>6)&3, (b>>4)&3, (b>>2)&3, b&3
  code = copies of the .snp reference allele (0,1,2), 3 = missing; the last
  byte of a record carries 1 real code and 3 zero padding codes.
"""
import argparse
import hashlib
import json
import os
import random
import re
import sys

DATASET_ID = "aadr_v66_1240k_ag_pseudohaploid_genotype_codes_u8"
SERIES_ID = "aadr_1240k_ag_pseudohaploid_genotype_code_u8"

NIND = 23089
NSNP = 1233013
RLEN = (NSNP + 3) // 4  # 308254
HEADER_LEN = 48
GENO_SIZE = 7117276654
HEADER_TEXT = b"TGENO   23089 1233013 5b63c3d2 5ccb0c38"  # three spaces after the magic, as served
IND_HASH = 0x5B63C3D2

FILES = {
    # name: (datafile id, size, md5)
    "geno": (13994829, 7117276654, "5ea1d2675a271c81e55b8f8b08b3ff3b", "v66.p1_1240K.aadr.patch.PUB.geno"),
    "ind": (13994513, 1017460, "19a434ac954bcd10dbb8dba1d1188a09", "v66.p1_1240K.aadr.patch.PUB.ind"),
    "snp": (13994514, 77679819, "50f66178fc81b8aa087cc4b135317e59", "v66.p1_1240K.aadr.patch.PUB.snp"),
    "anno": (13994515, 13443726, "a2db1ac16f0f3558ed66fb251e1d5c7d", "v66.p1_1240K.aadr.PUB.anno"),
    "md5sum": (13995422, 1769, "ef9e9d78750808e28d33b4074098c5e8", "v66.p1__files.md5sum"),
}

# Selection policy (documented in manifest/README; verify.sh re-applies it).
SUFFIX = ".AG"
ANNO_COL_GENETIC_ID = 0
ANNO_COL_MASTER_ID = 2
ANNO_COL_SUFFICES = 20
ANNO_COL_DATA_TYPE = 21
ANNO_COL_HITS_1240K = 26
ANNO_COL_ASSESSMENT = 47
ANNO_NCOLS = 49
DATA_TYPES = ("1240k", "1240K")
MIN_HITS_1240K = 460000  # ~40% of the ~1.15M autosomal 1240K targets
N_SELECT = 400

# Per-record acceptance (download check, build and verify all apply it).
ALLOWED_CODES = (0, 2, 3)  # pseudo-haploid: no heterozygote code 1
MAX_MISSING_SHARE = 0.70
MIN_CALLED_VS_ANNO = 0.90  # called codes >= 0.90 * anno autosomal hits
MAX_SINGLE_CODE_SHARE = 0.80

# Unpack tables: one translate table per 2-bit position (MSB first).
_POS_TABLES = [bytes(((b >> s) & 3) for b in range(256)) for s in (6, 4, 2, 0)]
# Repack tables: code -> code << shift.
_SHIFT_TABLES = [bytes(((v & 3) << s) if v < 4 else 0 for v in range(256)) for s in (6, 4, 2, 0)]


def unpack_record(packed, nsnp=NSNP):
    """Return (codes[:nsnp], padding codes) as bytes, MSB-first."""
    n = len(packed)
    out = bytearray(4 * n)
    for p in range(4):
        out[p::4] = packed.translate(_POS_TABLES[p])
    return bytes(out[:nsnp]), bytes(out[nsnp:])


def pack_codes(codes, rlen=RLEN):
    """Inverse of unpack_record (zero padding), independent big-int path."""
    if any(c > 3 for c in set(codes)):
        raise ValueError("code > 3")
    padded = bytes(codes) + bytes(4 * rlen - len(codes))
    acc = 0
    for p in range(4):
        part = padded[p::4].translate(_SHIFT_TABLES[p])
        acc |= int.from_bytes(part, "big")
    return acc.to_bytes(rlen, "big")


def pack_codes_slow(codes, rlen=RLEN):
    padded = list(codes) + [0] * (4 * rlen - len(codes))
    return bytes((padded[4 * j] << 6) | (padded[4 * j + 1] << 4) | (padded[4 * j + 2] << 2) | padded[4 * j + 3]
                 for j in range(rlen))


def eigensoft_hashit(s):
    h = 0
    for ch in s.encode("ascii"):
        h = (h * 23 + ch) & 0xFFFFFFFF
    return h


def eigensoft_hasharr(names):
    h = 0
    for name in names:
        h = ((h * 17) & 0xFFFFFFFF) ^ eigensoft_hashit(name)
    return h


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def fail(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- metadata

def meta_paths(download_dir):
    m = os.path.join(download_dir, "meta")
    return {
        "version_json": os.path.join(m, "dataset_version_14.0.json"),
        "md5sum": os.path.join(m, FILES["md5sum"][3]),
        "ind": os.path.join(m, FILES["ind"][3]),
        "anno": os.path.join(m, FILES["anno"][3]),
    }


def read_ind(path):
    rows = []
    with open(path, "r", encoding="ascii") as f:
        for line in f:
            parts = line.split()
            if len(parts) != 3:
                fail(f".ind line with {len(parts)} fields: {line!r}")
            rows.append(parts)
    if len(rows) != NIND:
        fail(f".ind has {len(rows)} rows, expected {NIND}")
    return rows


def read_anno(path):
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    lines = text.rstrip("\n").split("\n")
    header = lines[0].split("\t")
    if len(header) != ANNO_NCOLS:
        fail(f".anno header has {len(header)} columns, expected {ANNO_NCOLS}")
    expect = {
        ANNO_COL_GENETIC_ID: "Genetic ID",
        ANNO_COL_MASTER_ID: "Individual ID",
        ANNO_COL_SUFFICES: "Suffices",
        ANNO_COL_DATA_TYPE: "Data type",
        ANNO_COL_HITS_1240K: "SNPs hit on autosomal targets (Computed using easystats on 1240k snpset)",
        ANNO_COL_ASSESSMENT: "ASSESSMENT",
    }
    for col, prefix in expect.items():
        if not header[col].startswith(prefix):
            fail(f".anno column {col} is {header[col][:80]!r}, expected prefix {prefix!r}")
    rows = [line.split("\t") for line in lines[1:]]
    for r in rows:
        if len(r) != ANNO_NCOLS:
            fail(f".anno row with {len(r)} columns: {r[:2]}")
    if len(rows) != NIND:
        fail(f".anno has {len(rows)} rows, expected {NIND}")
    return rows


def cmd_metadata(args):
    p = meta_paths(args.download_dir)
    d = json.load(open(p["version_json"], encoding="utf-8"))["data"]
    if d.get("datasetPersistentId") != "doi:10.7910/DVN/FFIDCW":
        fail("dataset persistent id mismatch")
    if (d.get("versionNumber"), d.get("versionMinorNumber"), d.get("versionState")) != (14, 0, "RELEASED"):
        fail(f"unexpected version {d.get('versionNumber')}.{d.get('versionMinorNumber')} {d.get('versionState')}")
    lic = d.get("license") or {}
    if lic.get("rightsIdentifier") != "CC0-1.0" or "publicdomain/zero/1.0" not in lic.get("uri", ""):
        fail(f"license is not CC0-1.0: {lic}")
    if d.get("termsOfUse"):
        fail("dataset version carries termsOfUse text; re-review the license")
    byid = {f["dataFile"]["id"]: f for f in d.get("files", [])}
    for key, (fid, size, md5, name) in FILES.items():
        f = byid.get(fid)
        if f is None:
            fail(f"datafile {fid} ({name}) missing from version 14.0")
        df = f["dataFile"]
        if (df.get("filename"), df.get("filesize"), df.get("md5")) != (name, size, md5):
            fail(f"datafile {fid} metadata changed: {df.get('filename')} {df.get('filesize')} {df.get('md5')}")
        if f.get("restricted"):
            fail(f"datafile {fid} is restricted")
    # md5sum list (lines carry a leading line number in this release)
    listed = {}
    for line in open(p["md5sum"], encoding="ascii"):
        m = re.search(r"([0-9a-f]{32})\s+(\S+)\s*$", line)
        if m:
            listed[m.group(2)] = m.group(1)
    for key in ("geno", "ind", "snp", "anno"):
        _, _, md5, name = FILES[key]
        if listed.get(name) != md5:
            fail(f"md5sum list entry for {name} is {listed.get(name)}, expected {md5}")
    for key in ("ind", "anno", "md5sum"):
        _, size, md5, name = FILES[key]
        path = p["md5sum"] if key == "md5sum" else p[key]
        if os.path.getsize(path) != size or md5_file(path) != md5:
            fail(f"{name} size/md5 mismatch")
    ind = read_ind(p["ind"])
    anno = read_anno(p["anno"])
    for i, (a, b) in enumerate(zip(ind, anno)):
        if a[0] != b[ANNO_COL_GENETIC_ID]:
            fail(f".ind/.anno order mismatch at row {i}: {a[0]} vs {b[0]}")
    h = eigensoft_hasharr([r[0] for r in ind])
    if h != IND_HASH:
        fail(f".ind EIGENSOFT hash {h:08x} != header {IND_HASH:08x}")
    print(f"metadata ok: version 14.0 CC0-1.0, .ind/.anno {NIND} rows aligned, .ind hash {h:08x}")


# ---------------------------------------------------------------- selection

def select(ind, anno):
    """Return the deterministic list of selected .ind row indices (sorted)."""
    best = {}
    for i, r in enumerate(anno):
        gid = r[ANNO_COL_GENETIC_ID]
        if not gid.endswith(SUFFIX) or ind[i][0] != gid:
            continue
        if r[ANNO_COL_SUFFICES] != "AG" or r[ANNO_COL_DATA_TYPE] not in DATA_TYPES:
            continue
        if r[ANNO_COL_ASSESSMENT] != "Pass":
            continue
        try:
            hits = int(r[ANNO_COL_HITS_1240K])
        except ValueError:
            continue
        if hits < MIN_HITS_1240K:
            continue
        master = r[ANNO_COL_MASTER_ID]
        # dedupe on the master Individual ID: keep the row with most hits (first on tie)
        if master not in best or hits > int(anno[best[master]][ANNO_COL_HITS_1240K]):
            best[master] = i
    eligible = sorted(best.values())
    n = len(eligible)
    if n < N_SELECT:
        fail(f"only {n} eligible individuals")
    picks = [eligible[(2 * k + 1) * n // (2 * N_SELECT)] for k in range(N_SELECT)]
    if len(set(picks)) != N_SELECT:
        fail("selection produced duplicates")
    return picks, n


def safe_name(gid):
    return re.sub(r"[^A-Za-z0-9._-]", "_", gid)


def plan_rows(download_dir):
    p = meta_paths(download_dir)
    ind = read_ind(p["ind"])
    anno = read_anno(p["anno"])
    picks, n = select(ind, anno)
    rows = []
    for k, i in enumerate(picks):
        r = anno[i]
        start = HEADER_LEN + i * RLEN
        rows.append({
            "seq": k, "ind_row": i, "genetic_id": r[ANNO_COL_GENETIC_ID], "master_id": r[ANNO_COL_MASTER_ID],
            "sex": ind[i][1], "group_id": ind[i][2], "hits_1240k": int(r[ANNO_COL_HITS_1240K]),
            "start": start, "end": start + RLEN - 1,
        })
    return rows, n


PLAN_FIELDS = ["seq", "ind_row", "genetic_id", "master_id", "sex", "group_id", "hits_1240k", "start", "end"]


def cmd_plan(args):
    rows, n = plan_rows(args.download_dir)
    print(f"eligible={n} selected={len(rows)}", file=sys.stderr)
    for r in rows:
        print("\t".join(str(r[f]) for f in PLAN_FIELDS))


def read_plan(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        parts = line.rstrip("\n").split("\t")
        r = dict(zip(PLAN_FIELDS, parts))
        for f in ("seq", "ind_row", "hits_1240k", "start", "end"):
            r[f] = int(r[f])
        rows.append(r)
    return rows


# ---------------------------------------------------------------- header / record checks

def check_header_bytes(b):
    if len(b) != HEADER_LEN:
        return f"header length {len(b)}"
    text = b.rstrip(b"\x00")
    if text != HEADER_TEXT or b[len(HEADER_TEXT):] != bytes(HEADER_LEN - len(HEADER_TEXT)):
        return f"header {b!r} != {HEADER_TEXT!r} + NUL padding"
    parts = text.split()
    if int(parts[1]) != NIND or int(parts[2]) != NSNP or int(parts[3], 16) != IND_HASH:
        return "header fields mismatch"
    if HEADER_LEN + NIND * RLEN != GENO_SIZE:
        return "geometry does not match the pinned .geno size"
    return None


def cmd_header(args):
    err = check_header_bytes(open(args.file, "rb").read())
    if err:
        fail(err)
    print(f"header ok: {HEADER_TEXT.decode()} (48 bytes; {NIND} x {RLEN}-byte records + 48 = {GENO_SIZE})")


def check_record(packed, hits):
    """Return (codes, stats) or raise ValueError with the reason."""
    if len(packed) != RLEN:
        raise ValueError(f"record length {len(packed)} != {RLEN}")
    codes, pad = unpack_record(packed)
    if pad != bytes(4 * RLEN - NSNP):
        raise ValueError(f"non-zero padding codes {list(pad)} (misaligned record?)")
    counts = [codes.count(bytes([c])) for c in range(4)]
    if counts[1] != 0:
        raise ValueError(f"heterozygote code 1 present ({counts[1]}x): not pseudo-haploid")
    if sum(counts) != NSNP:
        raise ValueError("count mismatch")
    if min(counts[0], counts[2]) == 0:
        raise ValueError(f"degenerate record counts {counts}")
    miss = counts[3] / NSNP
    called = counts[0] + counts[2]
    if miss > MAX_MISSING_SHARE:
        raise ValueError(f"missing share {miss:.3f} > {MAX_MISSING_SHARE}")
    if called < MIN_CALLED_VS_ANNO * hits:
        raise ValueError(f"called {called} < {MIN_CALLED_VS_ANNO} x anno hits {hits} (wrong record?)")
    if max(counts) / NSNP > MAX_SINGLE_CODE_SHARE:
        raise ValueError(f"single code share {max(counts) / NSNP:.3f} > {MAX_SINGLE_CODE_SHARE}")
    return codes, {"counts": counts, "missing_share": miss, "called": called}


def cmd_check(args):
    try:
        _, st = check_record(open(args.file, "rb").read(), args.hits)
    except ValueError as e:
        fail(f"{args.file}: {e}")
    print(f"ok {os.path.basename(args.file)} counts={st['counts']} missing={st['missing_share']:.3f}")


# ---------------------------------------------------------------- selftest

def cmd_selftest(args):
    rng = random.Random(1234)
    # 1. pack/unpack round trip on lengths with every remainder mod 4
    for nsnp in (1, 2, 3, 4, 5, 17, 1001):
        rlen = (nsnp + 3) // 4
        codes = bytes(rng.choice((0, 1, 2, 3)) for _ in range(nsnp))
        slow = pack_codes_slow(codes, rlen)
        fast = pack_codes(codes, rlen)
        if slow != fast:
            fail(f"selftest: fast/slow pack mismatch at nsnp={nsnp}")
        back, pad = unpack_record(fast, nsnp)
        if back != codes or pad != bytes(4 * rlen - nsnp):
            fail(f"selftest: unpack mismatch at nsnp={nsnp}")
    # 2. explicit MSB-first example: byte 0b10_00_11_10 -> codes 2,0,3,2
    if unpack_record(bytes([0b10001110]), 4)[0] != bytes([2, 0, 3, 2]):
        fail("selftest: MSB-first order")
    # 3. synthetic mini TGENO: 48-byte header, 3 records, offset slicing
    nsnp, nind = 9, 3
    rlen = (nsnp + 3) // 4
    recs = [bytes(rng.choice((0, 2, 3)) for _ in range(nsnp)) for _ in range(nind)]
    blob = f"TGENO {nind} {nsnp} 0 0".encode().ljust(48, b"\x00") + b"".join(pack_codes(r, rlen) for r in recs)
    if len(blob) != 48 + nind * rlen:
        fail("selftest: synthetic size")
    for i in range(nind):
        got = unpack_record(blob[48 + i * rlen:48 + (i + 1) * rlen], nsnp)[0]
        if got != recs[i]:
            fail(f"selftest: synthetic record {i}")
    # 4. EIGENSOFT hash on hand-computed values
    if eigensoft_hashit("A") != 65 or eigensoft_hashit("AB") != 65 * 23 + 66:
        fail("selftest: hashit")
    if eigensoft_hasharr(["A", "AB"]) != ((65 * 17) ^ (65 * 23 + 66)):
        fail("selftest: hasharr")
    # 5. header check accepts the pinned header and rejects a corrupted one
    if check_header_bytes(HEADER_TEXT.ljust(48, b"\x00")) is not None:
        fail("selftest: pinned header rejected")
    if check_header_bytes(HEADER_TEXT.replace(b"23089", b"23088").ljust(48, b"\x00")) is None:
        fail("selftest: corrupted header accepted")
    # 6. record check rejects a heterozygote and a shifted record
    good = bytes(rng.choice((0, 2, 2, 3)) for _ in range(NSNP))
    packed = pack_codes(good)
    check_record(packed, 100000)
    bad = bytearray(good)
    bad[10] = 1
    try:
        check_record(pack_codes(bytes(bad)), 100000)
        fail("selftest: code 1 accepted")
    except ValueError:
        pass
    try:
        check_record(packed[1:] + b"\xff", 100000)
        fail("selftest: shifted record accepted")
    except ValueError:
        pass
    print("selftest ok")


# ---------------------------------------------------------------- build

def record_path(download_dir, r):
    return os.path.join(download_dir, "records", f"{r['ind_row']:05d}.tgeno")


def sample_rel(r):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{r['seq']:03d}_{safe_name(r['genetic_id'])}.bin"


def cmd_build(args):
    plan = read_plan(os.path.join(args.download_dir, "plan.tsv"))
    if len(plan) != N_SELECT:
        fail(f"plan has {len(plan)} rows")
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    if os.path.isdir(out_dir):
        for name in os.listdir(out_dir):
            os.remove(os.path.join(out_dir, name))
    os.makedirs(out_dir, exist_ok=True)
    index_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    seen = set()
    totals = [0, 0, 0, 0]
    miss_shares = []
    with open(index_path + ".tmp", "w", encoding="utf-8") as idx:
        for r in plan:
            packed = open(record_path(args.download_dir, r), "rb").read()
            try:
                codes, st = check_record(packed, r["hits_1240k"])
            except ValueError as e:
                fail(f"{r['genetic_id']}: {e}")
            digest = sha256_bytes(codes)
            if digest in seen:
                fail(f"duplicate sample content {r['genetic_id']}")
            seen.add(digest)
            rel = sample_rel(r)
            with open(os.path.join(args.data_root, rel), "wb") as f:
                f.write(codes)
            for c in range(4):
                totals[c] += st["counts"][c]
            miss_shares.append(st["missing_share"])
            row = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": NSNP, "value_count": NSNP,
                "min": min(c for c in range(4) if st["counts"][c]), "max": max(c for c in range(4) if st["counts"][c]),
                "genetic_id": r["genetic_id"], "master_id": r["master_id"], "ind_row": r["ind_row"],
                "sex": r["sex"], "group_id": r["group_id"], "anno_hits_1240k": r["hits_1240k"],
                "code_counts": {str(c): st["counts"][c] for c in range(4)},
                "missing_share": round(st["missing_share"], 6),
                "source_byte_range": [r["start"], r["end"]], "packed_sha256": sha256_bytes(packed),
                "sha256": digest,
            }
            idx.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    stats = {
        "samples": len(plan), "values": len(plan) * NSNP, "bytes": len(plan) * NSNP,
        "code_totals": {str(c): totals[c] for c in range(4)},
        "missing_share_min": min(miss_shares), "missing_share_median": sorted(miss_shares)[len(miss_shares) // 2],
        "missing_share_max": max(miss_shares),
    }
    with open(args.stats, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2, sort_keys=True)
    print(json.dumps(stats, sort_keys=True))


# ---------------------------------------------------------------- verify

def parse_manifest_series(path):
    """Minimal parse of sample_count/total_size_bytes for our series (no tomllib dependency)."""
    try:
        import tomllib
        with open(path, "rb") as f:
            m = tomllib.load(f)
        return {s["id"]: s for s in m.get("series", [])}, m
    except ImportError:
        fail("python3 >= 3.11 (tomllib) required for verify")


def cmd_verify(args):
    dl = args.download_dir
    # 1. re-derive selection from the pinned metadata and compare with plan.tsv
    rows, n = plan_rows(dl)
    plan = read_plan(os.path.join(dl, "plan.tsv"))
    if [(r["ind_row"], r["genetic_id"], r["start"]) for r in rows] != [(r["ind_row"], r["genetic_id"], r["start"]) for r in plan]:
        fail("plan.tsv differs from re-derived selection")
    if len({r["master_id"] for r in rows}) != N_SELECT:
        fail("duplicate master IDs in selection")
    if any(not r["genetic_id"].endswith(SUFFIX) for r in rows):
        fail("non-.AG row selected")
    err = check_header_bytes(open(os.path.join(dl, "header.bin"), "rb").read())
    if err:
        fail(err)
    # 2. index rows
    index_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    idx = [json.loads(line) for line in open(index_path, encoding="utf-8")]
    if len(idx) != N_SELECT:
        fail(f"index has {len(idx)} rows")
    seen = set()
    total_bytes = 0
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(out_dir))
    if len(on_disk) != N_SELECT:
        fail(f"{len(on_disk)} files in sample dir")
    for r, row in zip(rows, idx):
        rel = sample_rel(r)
        if row["sample_path"] != rel or row["genetic_id"] != r["genetic_id"]:
            fail(f"index row mismatch for {r['genetic_id']}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"), ("bit_width", 8),
                     ("endianness", "little"), ("element_size_bytes", 1), ("sample_size_bytes", NSNP), ("value_count", NSNP)):
            if row.get(k) != v:
                fail(f"index field {k}={row.get(k)!r} for {rel}")
        codes = open(os.path.join(args.data_root, rel), "rb").read()
        if len(codes) != NSNP:
            fail(f"{rel}: size {len(codes)}")
        packed = open(record_path(dl, r), "rb").read()
        # independent path: re-pack the sample with big-int arithmetic and compare byte-exact
        if pack_codes(codes) != packed:
            fail(f"{rel}: re-packed sample differs from source record")
        counts = [0, 0, 0, 0]
        for v, cnt in zip(*_value_counts(codes)):
            counts[v] = cnt
        if counts[1] or sum(counts) != NSNP:
            fail(f"{rel}: alphabet violation {counts}")
        if min(counts[0], counts[2]) == 0 or max(counts) / NSNP > MAX_SINGLE_CODE_SHARE:
            fail(f"{rel}: degenerate {counts}")
        if counts[3] / NSNP > MAX_MISSING_SHARE or counts[0] + counts[2] < MIN_CALLED_VS_ANNO * r["hits_1240k"]:
            fail(f"{rel}: missingness policy violated {counts}")
        if row["code_counts"] != {str(c): counts[c] for c in range(4)}:
            fail(f"{rel}: index code_counts stale")
        if row["min"] != min(c for c in range(4) if counts[c]) or row["max"] != max(c for c in range(4) if counts[c]):
            fail(f"{rel}: index min/max stale")
        d = sha256_bytes(codes)
        if d != row["sha256"] or d in seen:
            fail(f"{rel}: sha256 mismatch or duplicate")
        seen.add(d)
        total_bytes += len(codes)
    # 3. manifest totals
    series, manifest = parse_manifest_series(args.manifest)
    s = series.get(SERIES_ID)
    if s is None:
        fail("series missing from manifest")
    if s.get("sample_count") != N_SELECT or s.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} != {N_SELECT}/{total_bytes}")
    print(f"verify ok: {N_SELECT} samples, {total_bytes} bytes, eligible pool {n}")


def _value_counts(codes):
    vals = [0, 1, 2, 3]
    return vals, [codes.count(bytes([v])) for v in vals]


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("metadata", "plan"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
    p = sub.add_parser("header")
    p.add_argument("--file", required=True)
    p = sub.add_parser("check")
    p.add_argument("--file", required=True)
    p.add_argument("--hits", type=int, required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("build")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--stats", required=True)
    p = sub.add_parser("verify")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"metadata": cmd_metadata, "plan": cmd_plan, "header": cmd_header, "check": cmd_check,
     "selftest": cmd_selftest, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
