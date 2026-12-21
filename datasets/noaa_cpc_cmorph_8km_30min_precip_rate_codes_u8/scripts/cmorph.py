#!/usr/bin/env python3
"""NOAA CPC CMORPH legacy 8 km / 30 min 1-byte files -> raw uint8 'cmorph' fields.

Each hourly file CMORPH_8KM-30MIN_YYYYMMDDHH.Z is Unix compress (LZW, magic
1f 9d).  Decompressed it is exactly 6 * N bytes, N = 4948 * 1649 = 8,159,252:

    block 0: cmorph  (HH:00 half hour)   <- kept
    block 1: time    (HH:00)             dropped
    block 2: satid   (HH:00)             dropped
    block 3: cmorph  (HH:30 half hour)   <- kept
    block 4: time    (HH:30)             dropped
    block 5: satid   (HH:30)             dropped

(GrADS control file CMORPH_8km-30-minute.ctl: VARS 3 cmorph/time/satid, 1 byte
each, UNDEF 255, XDEF 4948, YDEF 1649 with OPTIONS yrev, i.e. rows stored
north to south; TDEF 30mn.)  cmorph codes x 0.2 = mm/h, 255 = undefined.

Subcommands (pure standard library; build decompresses with the gzip CLI,
verify with the pure-Python LZW decoder below, so the two paths are
independent):

    selftest                      synthetic LZW round trips + policy unit tests
    check-file --file F --stamp S download-time semantic validation of one .Z
    check-aux --dir D             validate pinned .ctl / notice text
    build  --sources --downloads --data-root --manifest
    verify --sources --downloads --data-root --manifest
"""

import argparse
import collections
import hashlib
import json
import os
import random
import subprocess
import sys

DATASET_ID = "noaa_cpc_cmorph_8km_30min_precip_rate_codes_u8"
SERIES_ID = "cmorph_8km_30min_precip_rate_code_u8"
NX = 4948
NY = 1649
N = NX * NY  # 8,159,252
NBLOCKS = 6
KEEP_BLOCKS = (0, 3)  # cmorph of the HH:00 and HH:30 half hours
TIME_BLOCKS = (1, 4)
SATID_BLOCKS = (2, 5)
UNDEF = 255

# --- policy (shared by download check, build and verify) -------------------
MAX_UNDEF_FRACTION = 0.05      # screener: 255 under ~5%
MIN_ZERO_FRACTION = 0.50       # zero = measured no rain; must dominate
MAX_ZERO_FRACTION = 0.99       # but a field with <1% non-zero is degenerate
MIN_RAIN_FRACTION = 0.005      # codes 1..254
MIN_DISTINCT_CODES = 60        # per sample
MIN_FAMILY_DISTINCT = 150      # over all samples
MIN_MAX_RAIN_CODE = 60         # >= 12 mm/h somewhere on the globe
TIME_MAX_CODE = 60             # time block: small minute-like codes + 255
TIME_MIN_DISTINCT = 3
SATID_ALLOWED = frozenset({16, 17, 18, 118, 119, 151, 152, 255})
SATID_MIN_DISTINCT = 3

CTL_SHA256 = "1750ccd77f2ea723af186cde93405fedf6beb059f79fe1f2159455ed84c77650"
NOTICE_SHA256 = "1a72516ee1975d5e1215796cd0d8411b450947a3e74cc9f0e0dbec7320072419"
SOURCES_SHA256 = "8dae590ebab23ca30b3726c58774fc359bec381f98a18aef007cec038036f17a"
EXPECTED_FILES = 36
EXPECTED_SAMPLES = 72


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


# --- Unix compress (.Z) LZW decoder -----------------------------------------
def lzw_decompress(data):
    """Decode a Unix `compress` (.Z) stream, ncompress semantics.

    Codes are LSB-first, start at 9 bits and grow to maxbits.  Codes are
    written in groups of 8 (n_bits bytes); on a width change or a CLEAR (256,
    block mode) the remainder of the current group is skipped.
    """
    if len(data) < 3 or data[0] != 0x1F or data[1] != 0x9D:
        raise ValueError("not a .Z stream (bad magic)")
    flags = data[2]
    maxbits = flags & 0x1F
    block_mode = bool(flags & 0x80)
    if flags & 0x60:
        raise ValueError("reserved .Z flag bits set")
    if not 9 <= maxbits <= 16:
        raise ValueError("unsupported maxbits %d" % maxbits)
    maxmaxcode = 1 << maxbits
    buf = bytes(data[3:]) + b"\x00\x00\x00"
    total_bits = (len(data) - 3) * 8

    nb = 9
    maxcode = (1 << nb) - 1
    mask = (1 << nb) - 1
    free_ent = 257 if block_mode else 256
    table = [bytes((i,)) for i in range(256)]
    table.extend([b""] * (maxmaxcode - 256))
    out = []
    pos = 0
    base = 0
    oldcode = -1
    prev = b""
    frombytes = int.from_bytes
    while True:
        if free_ent > maxcode:
            group = nb * 8
            k = pos - base
            pos = base + ((k + group - 1) // group) * group
            base = pos
            nb += 1
            maxcode = maxmaxcode if nb == maxbits else (1 << nb) - 1
            mask = (1 << nb) - 1
        if pos + nb > total_bits:
            break
        p = pos >> 3
        code = (frombytes(buf[p:p + 3], "little") >> (pos & 7)) & mask
        pos += nb
        if oldcode == -1:
            if code >= 256:
                raise ValueError("first code %d is not a literal" % code)
            oldcode = code
            prev = table[code]
            out.append(prev)
            continue
        if code == 256 and block_mode:
            group = nb * 8
            k = pos - base
            pos = base + ((k + group - 1) // group) * group
            base = pos
            nb = 9
            maxcode = (1 << nb) - 1
            mask = (1 << nb) - 1
            free_ent = 256  # next code adds a junk entry at 256 (ncompress)
            continue
        if code < free_ent:
            cur = table[code]
            if not cur:
                raise ValueError("reference to undefined code %d" % code)
        elif code == free_ent:
            cur = prev + prev[:1]  # KwKwK
        else:
            raise ValueError("code %d beyond free_ent %d" % (code, free_ent))
        out.append(cur)
        if free_ent < maxmaxcode:
            table[free_ent] = prev + cur[:1]
            free_ent += 1
        prev = cur
        oldcode = code
    return b"".join(out)


def lzw_compress(raw, maxbits=16, clear_every=None):
    """Synthetic .Z encoder used only by the self-test (block mode).

    clear_every: emit a CLEAR code after this many output codes (and reset the
    dictionary), to exercise the CLEAR path of the decoders.
    """
    maxmaxcode = 1 << maxbits
    codes = []
    dic = {bytes((i,)): i for i in range(256)}
    enc_free = 257
    w = b""
    since_clear = 0
    for b in raw:
        c = bytes((b,))
        wc = w + c
        if wc in dic:
            w = wc
            continue
        codes.append(dic[w])
        since_clear += 1
        if enc_free < maxmaxcode:
            dic[wc] = enc_free
            enc_free += 1
        w = c
        if clear_every and since_clear >= clear_every:
            codes.append(256)
            dic = {bytes((i,)): i for i in range(256)}
            enc_free = 257
            since_clear = 0
    if w:
        codes.append(dic[w])
    # pack, simulating the decoder's free_ent to decide code widths
    out = bytearray()
    pos = 0
    base = 0
    nb = 9
    maxcode = (1 << nb) - 1
    free = 257
    first = True
    for code in codes:
        if free > maxcode:
            group = nb * 8
            pos = base + ((pos - base + group - 1) // group) * group
            base = pos
            nb += 1
            maxcode = maxmaxcode if nb == maxbits else (1 << nb) - 1
        assert code < (1 << nb)
        end = (pos + nb + 7) // 8
        if len(out) < end:
            out.extend(bytes(end - len(out)))
        v = code << (pos & 7)
        p = pos >> 3
        while v:
            out[p] |= v & 0xFF
            v >>= 8
            p += 1
        pos += nb
        if code == 256:
            group = nb * 8
            pos = base + ((pos - base + group - 1) // group) * group
            base = pos
            nb = 9
            maxcode = (1 << nb) - 1
            free = 256
            continue
        if first:
            first = False
        elif free < maxmaxcode:
            free += 1
    end = (pos + 7) // 8
    if len(out) < end:
        out.extend(bytes(end - len(out)))
    return bytes((0x1F, 0x9D, 0x80 | maxbits)) + bytes(out)


def gzip_decompress_bytes(data):
    r = subprocess.run(["gzip", "-dc"], input=data, capture_output=True)
    if r.returncode != 0:
        raise ValueError("gzip -dc failed: %s" % r.stderr.decode(errors="replace").strip())
    return r.stdout


def gzip_decompress_file(path):
    r = subprocess.run(["gzip", "-dc", path], capture_output=True)
    if r.returncode != 0:
        raise ValueError("gzip -dc %s failed: %s" % (path, r.stderr.decode(errors="replace").strip()))
    return r.stdout


# --- policy -----------------------------------------------------------------
def field_stats(blk):
    """Stats of one kept cmorph block (uint8 codes)."""
    counts = [0] * 256
    for v, c in collections.Counter(blk).items():
        counts[v] = c
    n = len(blk)
    distinct = sum(1 for c in counts if c)
    rain = n - counts[0] - counts[UNDEF]
    nz = [v for v in range(255) if counts[v]]
    return {
        "counts": counts,
        "distinct_codes": distinct,
        "zero_fraction": counts[0] / n,
        "undef_fraction": counts[UNDEF] / n,
        "rain_fraction": rain / n,
        "max_rain_code": max(nz) if nz else 0,
        "min": min(v for v in range(256) if counts[v]),
        "max": max(v for v in range(256) if counts[v]),
    }


def field_policy(st, label):
    errs = []
    if st["undef_fraction"] > MAX_UNDEF_FRACTION:
        errs.append("undefined (255) fraction %.4f > %.2f" % (st["undef_fraction"], MAX_UNDEF_FRACTION))
    if not MIN_ZERO_FRACTION <= st["zero_fraction"] <= MAX_ZERO_FRACTION:
        errs.append("zero fraction %.4f outside [%.2f, %.2f]" % (st["zero_fraction"], MIN_ZERO_FRACTION, MAX_ZERO_FRACTION))
    if st["rain_fraction"] < MIN_RAIN_FRACTION:
        errs.append("rain fraction %.4f < %.3f" % (st["rain_fraction"], MIN_RAIN_FRACTION))
    if st["distinct_codes"] < MIN_DISTINCT_CODES:
        errs.append("only %d distinct codes" % st["distinct_codes"])
    if st["max_rain_code"] < MIN_MAX_RAIN_CODE:
        errs.append("max rain code %d < %d" % (st["max_rain_code"], MIN_MAX_RAIN_CODE))
    return ["%s: %s" % (label, e) for e in errs]


def aux_policy(raw, label):
    """Dropped blocks must look like time / satid: proves the block offsets."""
    errs = []
    for b in TIME_BLOCKS:
        vals = set(raw[b * N:(b + 1) * N])
        bad = [v for v in vals if v != UNDEF and v > TIME_MAX_CODE]
        if bad or len(vals) < TIME_MIN_DISTINCT:
            errs.append("%s: block %d is not a time block (values %s)" % (label, b, sorted(vals)[:40]))
    for b in SATID_BLOCKS:
        vals = set(raw[b * N:(b + 1) * N])
        if not vals <= SATID_ALLOWED or len(vals) < SATID_MIN_DISTINCT:
            errs.append("%s: block %d is not a satid block (values %s)" % (label, b, sorted(vals)[:40]))
    return errs


def check_raw(raw, label):
    """Full semantic check of one decompressed file; returns (errors, stats)."""
    if len(raw) != NBLOCKS * N:
        return ["%s: decompressed length %d != 6*N = %d" % (label, len(raw), NBLOCKS * N)], []
    errs = aux_policy(raw, label)
    stats = []
    for h, b in enumerate(KEEP_BLOCKS):
        blk = raw[b * N:(b + 1) * N]
        st = field_stats(blk)
        errs += field_policy(st, "%s half %d" % (label, h))
        stats.append(st)
    return errs, stats


# --- helpers ----------------------------------------------------------------
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_sources(path):
    if sha256_file(path) != SOURCES_SHA256:
        die("sources.tsv sha256 does not match the pinned value")
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != ["stamp", "filename", "size_bytes", "sha256", "last_modified"]:
            die("unexpected sources.tsv header %r" % header)
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            stamp, fn, size, sha, lm = line.split("\t")
            if fn != "CMORPH_8KM-30MIN_%s.Z" % stamp or len(stamp) != 10:
                die("bad sources row %r" % line)
            rows.append({"stamp": stamp, "filename": fn, "size": int(size), "sha256": sha, "last_modified": lm})
    stamps = [r["stamp"] for r in rows]
    if len(rows) != EXPECTED_FILES or stamps != sorted(stamps) or len(set(stamps)) != len(stamps):
        die("sources.tsv must list %d distinct files in time order" % EXPECTED_FILES)
    if len({s[:8] for s in stamps}) != EXPECTED_FILES:
        die("sources.tsv must list one file per day")
    return rows


def sample_name(stamp, half):
    return "cmorph_8km_%s_%s%s.u8" % (stamp[:8], stamp[8:10], "00" if half == 0 else "30")


def valid_time(stamp, half):
    return "%s-%s-%sT%s:%s:00Z" % (stamp[0:4], stamp[4:6], stamp[6:8], stamp[8:10], "00" if half == 0 else "30")


def read_manifest_series(manifest):
    import tomllib
    with open(manifest, "rb") as f:
        m = tomllib.load(f)
    if m.get("dataset_id") != DATASET_ID:
        die("manifest dataset_id mismatch")
    ser = [s for s in m["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        die("manifest must have exactly one series %s" % SERIES_ID)
    return ser[0]


# --- subcommands ------------------------------------------------------------
def cmd_selftest(_args):
    rng = random.Random(20171002)
    cases = [b"", b"a", b"abababababababab", b"\x00" * 100000, bytes(range(256)) * 40]
    # field-like data: long zero runs with sparse small codes and 255 patches
    fl = bytearray(300000)
    for _ in range(4000):
        i = rng.randrange(len(fl) - 200)
        for j in range(rng.randrange(1, 200)):
            fl[i + j] = min(254, int(rng.expovariate(0.08)))
    for i in range(1000, 3000):
        fl[i] = 255
    cases.append(bytes(fl))
    cases.append(bytes(rng.randrange(256) for _ in range(200000)))  # forces 16-bit codes + full table
    n = 0
    for raw in cases:
        for maxbits, clear_every in ((16, None), (12, None), (9, None), (16, 3000), (13, 700)):
            z = lzw_compress(raw, maxbits=maxbits, clear_every=clear_every)
            mine = lzw_decompress(z) if raw else b""
            if raw and mine != raw:
                die("selftest: pure-Python LZW mismatch (len %d, maxbits %d, clear %s)" % (len(raw), maxbits, clear_every))
            if raw:
                ref = gzip_decompress_bytes(z)
                if ref != raw:
                    die("selftest: gzip -dc disagrees with synthetic encoder (len %d, maxbits %d, clear %s)" % (len(raw), maxbits, clear_every))
            n += 1
    # negatives
    for bad in (b"\x1f\x8b\x08", b"\x1f\x9d\x90\xff\xff\xff\xff"):
        try:
            lzw_decompress(bad + b"\xff" * 8)
        except ValueError:
            pass
        else:
            die("selftest: corrupt stream accepted")
    # block geometry / policy on a synthetic 6*N file
    raw = bytearray(NBLOCKS * N)
    for b in TIME_BLOCKS:
        raw[b * N:(b + 1) * N] = (bytes(range(7)) * (N // 7 + 1))[:N]
    for b in SATID_BLOCKS:
        raw[b * N:(b + 1) * N] = (bytes((16, 17, 118, 151, 255)) * (N // 5 + 1))[:N]
    for b in KEEP_BLOCKS:
        blk = bytearray(N)
        step = 13
        for i in range(0, N, step):
            blk[i] = (i // step) % 120 + 1  # ~7.7% rain, codes 1..120
        blk[0:N // 100] = b"\xff" * (N // 100)
        raw[b * N:(b + 1) * N] = blk
    errs, stats = check_raw(bytes(raw), "synthetic")
    if errs:
        die("selftest: synthetic valid file rejected: %s" % errs)
    swapped = bytes(raw[N:2 * N]) + bytes(raw[0:N]) + bytes(raw[2 * N:])
    if not check_raw(swapped, "swapped")[0]:
        die("selftest: misaligned blocks accepted")
    if not check_raw(bytes(raw[:-1]), "short")[0]:
        die("selftest: short file accepted")
    flat = bytearray(raw)
    flat[0:N] = bytes(N)
    if not check_raw(bytes(flat), "flat")[0]:
        die("selftest: all-zero field accepted")
    print("selftest ok: %d LZW round trips (pure-Python and gzip -dc agree), policy negatives rejected" % n)


def cmd_list(args):
    for r in read_sources(args.sources):
        print("%s\t%s\t%d\t%s" % (r["stamp"], r["filename"], r["size"], r["sha256"]))


def cmd_check_file(args):
    with open(args.file, "rb") as f:
        z = f.read()
    if z[:2] != b"\x1f\x9d":
        die("%s: not a Unix compress (.Z) file" % args.file)
    raw = gzip_decompress_bytes(z)
    errs, stats = check_raw(raw, args.stamp)
    if errs:
        die("; ".join(errs))
    print("%s ok: %s" % (args.stamp, ", ".join(
        "half%d zero=%.3f undef=%.4f rain=%.4f distinct=%d max=%d" % (
            h, s["zero_fraction"], s["undef_fraction"], s["rain_fraction"], s["distinct_codes"], s["max_rain_code"])
        for h, s in enumerate(stats))))


def cmd_check_aux(args):
    ctl = os.path.join(args.dir, "CMORPH_8km-30-minute.ctl")
    notice = os.path.join(args.dir, "NOTICE-OF-TEMINATION-OF-THESE-CMORPH-DATA-LOCATIONS")
    if sha256_file(ctl) != CTL_SHA256:
        die("control file sha256 mismatch")
    if sha256_file(notice) != NOTICE_SHA256:
        die("termination notice sha256 mismatch")
    text = open(ctl, encoding="ascii").read()
    for needle in ("UNDEF  255", "XDEF 4948", "YDEF 1649", "OPTIONS yrev", "VARS 3", "cmorph   1", "time     1",
                   "satid    1", "mult. by 0.2 to get mm/hr", "30mn"):
        if needle not in text:
            die("control file lacks %r" % needle)
    ntext = open(notice, encoding="ascii").read()
    for needle in ("char*1", "north to south", "/precip/global_CMORPH/30min_8km"):
        if needle not in ntext:
            die("notice lacks %r" % needle)
    print("aux ok: control file and termination notice match pins and expected layout")


def file_path(downloads, row):
    return os.path.join(downloads, "files", row["filename"])


def check_pinned(downloads, rows):
    for r in rows:
        p = file_path(downloads, r)
        if not os.path.isfile(p):
            die("missing download %s" % p)
        if os.path.getsize(p) != r["size"]:
            die("size mismatch %s" % p)
        if sha256_file(p) != r["sha256"]:
            die("sha256 mismatch %s" % p)


def cmd_build(args):
    rows = read_sources(args.sources)
    check_pinned(args.downloads, rows)
    aux = argparse.Namespace(dir=os.path.join(args.downloads, "aux"))
    cmd_check_aux(aux)
    ser = read_manifest_series(args.manifest)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(args.data_root, "index", DATASET_ID)
    filt_dir = os.path.join(args.data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, fn))
    index_rows = []
    seen = {}
    family = [0] * 256
    for r in rows:
        raw = gzip_decompress_file(file_path(args.downloads, r))
        errs, stats = check_raw(raw, r["stamp"])
        if errs:
            die("; ".join(errs))
        for h, b in enumerate(KEEP_BLOCKS):
            blk = raw[b * N:(b + 1) * N]
            st = stats[h]
            digest = hashlib.sha256(blk).hexdigest()
            if digest in seen:
                die("duplicate field %s half %d == %s" % (r["stamp"], h, seen[digest]))
            seen[digest] = "%s half %d" % (r["stamp"], h)
            for v in range(256):
                family[v] += st["counts"][v]
            name = sample_name(r["stamp"], h)
            tmp = os.path.join(out_dir, name + ".tmp")
            with open(tmp, "wb") as f:
                f.write(blk)
            os.replace(tmp, os.path.join(out_dir, name))
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": "samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, name),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": N,
                "value_count": N,
                "shape": [NY, NX],
                "axes": ["lat_north_to_south", "lon_east_from_0"],
                "source_file": r["filename"],
                "source_block": b,
                "valid_time": valid_time(r["stamp"], h),
                "sha256": digest,
                "min": st["min"],
                "max": st["max"],
                "distinct_codes": st["distinct_codes"],
                "zero_fraction": round(st["zero_fraction"], 6),
                "undef_fraction": round(st["undef_fraction"], 6),
                "rain_fraction": round(st["rain_fraction"], 6),
                "max_rain_code": st["max_rain_code"],
            })
        print("built %s: %s" % (r["stamp"], ", ".join(
            "half%d zero=%.3f undef=%.4f distinct=%d max=%d" % (
                h, s["zero_fraction"], s["undef_fraction"], s["distinct_codes"], s["max_rain_code"])
            for h, s in enumerate(stats))))
    fam_distinct = sum(1 for c in family if c)
    if fam_distinct < MIN_FAMILY_DISTINCT:
        die("family uses only %d distinct codes" % fam_distinct)
    total = len(index_rows) * N
    if len(index_rows) != EXPECTED_SAMPLES:
        die("expected %d samples, built %d" % (EXPECTED_SAMPLES, len(index_rows)))
    if ser["sample_count"] != len(index_rows) or ser["total_size_bytes"] != total:
        die("manifest sample_count/total_size_bytes (%s/%s) != realized (%d/%d)" % (
            ser["sample_count"], ser["total_size_bytes"], len(index_rows), total))
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    allc = sum(family)
    summary = {
        "samples": len(index_rows),
        "total_bytes": total,
        "family_distinct_codes": fam_distinct,
        "family_zero_fraction": family[0] / allc,
        "family_undef_fraction": family[UNDEF] / allc,
        "family_code_counts": family,
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    print("build ok: %d samples, %d bytes, family distinct codes %d, zero share %.4f, undef share %.5f" % (
        len(index_rows), total, fam_distinct, family[0] / allc, family[UNDEF] / allc))


def cmd_verify(args):
    rows = read_sources(args.sources)
    check_pinned(args.downloads, rows)
    cmd_check_aux(argparse.Namespace(dir=os.path.join(args.downloads, "aux")))
    ser = read_manifest_series(args.manifest)
    idx_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as f:
        index = [json.loads(line) for line in f if line.strip()]
    if len(index) != EXPECTED_SAMPLES:
        die("index has %d rows, expected %d" % (len(index), EXPECTED_SAMPLES))
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    expected_names = set()
    by_path = {row["sample_path"]: row for row in index}
    if len(by_path) != len(index):
        die("duplicate sample_path in index")
    family = collections.Counter()
    digests = set()
    total = 0
    for r in rows:
        with open(file_path(args.downloads, r), "rb") as f:
            raw = lzw_decompress(f.read())  # independent of build's gzip path
        if len(raw) != NBLOCKS * N:
            die("%s: pure-Python LZW length %d != %d" % (r["stamp"], len(raw), NBLOCKS * N))
        errs = aux_policy(raw, r["stamp"])
        if errs:
            die("; ".join(errs))
        for h in (0, 1):
            off = (0, 3 * N)[h]
            blk = raw[off:off + N]
            name = sample_name(r["stamp"], h)
            expected_names.add(name)
            rel = "samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, name)
            row = by_path.get(rel)
            if row is None:
                die("index lacks %s" % rel)
            spath = os.path.join(args.data_root, rel)
            with open(spath, "rb") as f:
                got = f.read()
            if got != blk:
                die("%s differs from independent decode of %s block %d" % (rel, r["filename"], off // N))
            # independent counting: bytes.count per code
            counts = [blk.count(bytes((v,))) for v in range(256)]
            if sum(counts) != N:
                die("count mismatch")
            present = [v for v in range(256) if counts[v]]
            st = {
                "distinct_codes": len(present),
                "zero_fraction": counts[0] / N,
                "undef_fraction": counts[UNDEF] / N,
                "rain_fraction": (N - counts[0] - counts[UNDEF]) / N,
                "max_rain_code": max([v for v in present if v != UNDEF] or [0]),
            }
            errs = field_policy(st, "%s half %d" % (r["stamp"], h))
            if errs:
                die("; ".join(errs))
            digest = hashlib.sha256(got).hexdigest()
            if digest in digests:
                die("duplicate sample %s" % rel)
            digests.add(digest)
            want = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": N, "value_count": N,
                "source_file": r["filename"], "valid_time": valid_time(r["stamp"], h), "sha256": digest,
                "min": present[0], "max": present[-1], "distinct_codes": st["distinct_codes"],
                "max_rain_code": st["max_rain_code"],
            }
            for k, v in want.items():
                if row.get(k) != v:
                    die("index field %s of %s is %r, expected %r" % (k, rel, row.get(k), v))
            if os.path.getsize(spath) != N:
                die("size of %s" % rel)
            for v in present:
                family[v] += counts[v]
            total += N
        print("verified %s (both half hours byte-identical to pure-Python LZW decode)" % r["stamp"])
    actual = set(os.listdir(out_dir))
    if actual != expected_names:
        die("sample directory has unexpected files: %s" % sorted(actual ^ expected_names)[:5])
    if len(family) < MIN_FAMILY_DISTINCT:
        die("family uses only %d distinct codes" % len(family))
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total:
        die("manifest totals (%s/%s) != realized (%d/%d)" % (ser["sample_count"], ser["total_size_bytes"], len(index), total))
    print("verify ok: %d samples, %d bytes, family distinct codes %d" % (len(index), total, len(family)))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-file")
    p.add_argument("--file", required=True)
    p.add_argument("--stamp", required=True)
    p = sub.add_parser("list")
    p.add_argument("--sources", required=True)
    p = sub.add_parser("check-aux")
    p.add_argument("--dir", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "list": cmd_list, "check-file": cmd_check_file, "check-aux": cmd_check_aux,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
