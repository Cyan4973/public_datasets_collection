"""Independently re-derive and check the WSDOT loop-day samples.

usage: verify.py <DATA_ROOT> <RECIPE_DIR> [--quick]

Independence from build.py:
  * decompression: every daily member is decoded with the pure-Python
    Deflate64 decoder (scripts/deflate64.py), not `unzip`, and must match the
    central-directory size and CRC-32;
  * parsing: csv.reader with per-row int() conversion (build uses a byte-split
    fast path);
  * QC: re-implemented here from the pinned thresholds in pins.py, including
    the coarse-lattice tests (mult-21, mod-7 and the lattice-agnostic dip
    fraction) and the same-cabinet/direction partial-copy test
    (cabinet and direction read here from LoopsInfo.csv).
The re-derived set of kept loop-days, their bytes (struct.pack '<4320H') and
SHA-256 must equal the sample index and the files on disk. Then the files are
re-read as stored uint16 to check min/max, length, non-degeneracy, the
manifest totals, and the absence of stray files.

--quick skips the source re-derivation (index/file/manifest checks only).
"""

import csv
import hashlib
import io
import itertools
import json
import os
import struct
import sys
import tomllib
import zipfile
import zlib
from array import array
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deflate64  # noqa: E402
import pins  # noqa: E402

N = pins.ROWS_PER_DAY


def fail(msg):
    print("verify FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def decode_members(zpath, members):
    """Yield (member, decoded bytes) for each pinned member, via deflate64."""
    with open(zpath, "rb") as f:
        for (name, method, csize, usize, crc, off) in members:
            f.seek(off)
            lh = f.read(30)
            if lh[:4] != b"PK\x03\x04":
                fail("%s: no local header at %d" % (zpath, off))
            (meth,) = struct.unpack("<H", lh[8:10])
            nlen, elen = struct.unpack("<HH", lh[26:30])
            if f.read(nlen).decode("cp437") != name or meth != 9 or method != 9:
                fail("%s: local header mismatch for %s" % (zpath, name))
            f.seek(elen, 1)
            comp = f.read(csize)
            out, info = deflate64.inflate(comp, deflate64=True)
            del comp
            if not info["complete"] or len(out) != usize:
                fail("%s/%s: deflate64 decode incomplete (%d of %d bytes)" % (zpath, name, len(out), usize))
            if zlib.crc32(out) & 0xFFFFFFFF != crc:
                fail("%s/%s: CRC-32 mismatch after deflate64 decode" % (zpath, name))
            yield name, bytes(out)


def mainline_loops(dl):
    with zipfile.ZipFile(os.path.join(dl, pins.ARCHIVES["loops_info"][1])) as z:
        rows = list(csv.reader(io.TextIOWrapper(z.open("LoopsInfo.csv"), encoding="ascii")))
    hdr = rows[0]
    c_id, c_lt, c_ty, c_hov, c_cab, c_dir = (hdr.index(k) for k in (
        "LOOPID", "LOOPTYPE", "Type", "isHOV", "WSDOTCAB", "DIRECTION"))
    sel = {}
    for r in rows[1:]:
        if (r[c_lt].strip() == pins.MAINLINE_LOOPTYPE and r[c_ty].strip() == pins.MAINLINE_TYPE
                and r[c_hov].strip() == pins.MAINLINE_ISHOV):
            sel[int(r[c_id])] = (r[c_cab].strip(), r[c_dir].strip())
    if len(sel) != pins.EXPECTED_MAINLINE_LOOPS:
        fail("mainline loop count %d" % len(sel))
    return sel


def hhmmss(i):
    h, rem = divmod(i * 20, 3600)
    m, s = divmod(rem, 60)
    return "%02d%02d%02d" % (h, m, s)


def qc(rows, date):
    """rows: list of csv rows of one loop. Return (ok, values or reason)."""
    if len(rows) != N:
        return False, "time_grid"
    vals = []
    flagged = 0
    for i, r in enumerate(rows):
        if len(r) != 7:
            return False, "malformed"
        if r[1] != hhmmss(i) or r[2] != date:
            return False, "time_grid"
        if r[3] != "1":
            return False, "no_data"
        try:
            v = int(r[4])
        except ValueError:
            return False, "malformed"
        if not 0 <= v <= pins.SCANS_PER_INTERVAL or r[4].strip() != r[4] or r[4].startswith(("+", "-")):
            return False, "out_of_range"
        if r[5] not in pins.SOFT_FLAGS:
            return False, "hard_flag"
        flagged += r[5] != "0"
        vals.append(v)
    if flagged > pins.MAX_FLAGGED_ROWS:
        return False, "flag_share"
    hist = Counter(vals)
    if max(hist.values()) >= pins.MAX_TOP_VALUE_SHARE * N:
        return False, "fill"
    longest = max((len(list(g)) for v, g in itertools.groupby(vals) if v != 0), default=0)
    if longest >= pins.MAX_NONZERO_RUN:
        return False, "stuck"
    if len(hist) < pins.MIN_DISTINCT:
        return False, "low_distinct"
    nonzero = [v for v in vals if v]
    if sum(1 for v in nonzero if v % 3 == 0) > pins.MAX_MULT3_SHARE * len(nonzero):
        return False, "lattice3_class"
    if sum(1 for v in nonzero if v % 21 == 0) > pins.MAX_MULT21_SHARE * len(nonzero):
        return False, "coarse_lattice"
    if sum(1 for v in nonzero if v % 7 <= 1) > pins.MAX_MOD7_01_SHARE * len(nonzero):
        return False, "coarse_lattice"
    if dip_rejects(vals):
        return False, "coarse_lattice"
    return True, vals


def dip_rejects(vals):
    """Lattice-agnostic dip test, re-implemented with a dense count list and
    prefix sums: window sum s(v) = P[v+h+1] - P[v-h] - c[v]."""
    lo, hi, h = pins.DIP_V_MIN, pins.DIP_V_MAX, pins.DIP_HALF_WINDOW
    top = hi + h + 1
    c = [0] * (top + 1)
    for v in vals:
        if v <= top:
            c[v] += 1
    pre = [0]
    for x in c:
        pre.append(pre[-1] + x)
    flags = []
    for v in range(lo, hi + 1):
        s = pre[v + h + 1] - pre[max(v - h, 0)] - c[v]
        if s >= pins.DIP_MIN_WINDOW_SUM:
            flags.append(pins.DIP_RATIO_DEN * c[v] < s)
    return bool(flags) and pins.MAX_DIP_DEN * sum(flags) > pins.MAX_DIP_NUM * len(flags)


def partial_copy(vals, other):
    """True if vals copies `other` beyond MAX_NEAR_DUP_SHARE (shared equal non-zero
    positions over the union of non-zero positions)."""
    nz_a = {i for i, v in enumerate(vals) if v}
    nz_b = {i for i, v in enumerate(other) if v}
    union = nz_a | nz_b
    if not union:
        return False
    same = sum(1 for i in nz_a & nz_b if vals[i] == other[i])
    return same > pins.MAX_NEAR_DUP_SHARE * len(union)


def select_day(per_loop, date, cab_dir):
    """Apply qc, byte-identical and same-cabinet partial-copy rejection in
    ascending LOOPID order. Return {lid: values}."""
    kept = {}
    seen = set()
    for lid in sorted(per_loop):
        ok, res = qc(per_loop[lid], date)
        if not ok:
            continue
        key = tuple(res)
        if key in seen:
            continue
        seen.add(key)
        if any(cab_dir[o] == cab_dir[lid] and partial_copy(res, kept[o]) for o in kept):
            continue
        kept[lid] = res
    return kept


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    quick = "--quick" in sys.argv[3:]
    did, sid = pins.DATASET_ID, pins.SERIES_ID
    dl = os.path.join(data_root, "downloads", did)
    sample_dir = os.path.join(data_root, "samples", did, sid)
    idx_path = os.path.join(data_root, "index", did, "samples.jsonl")

    with open(idx_path) as f:
        index = [json.loads(line) for line in f]
    if not index:
        fail("empty index")
    by_path = {}
    for r in index:
        for k, v in (("dataset_id", did), ("series_id", sid), ("numeric_kind", "uint"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2),
                     ("value_count", N), ("sample_size_bytes", 2 * N)):
            if r.get(k) != v:
                fail("index row %s: %s=%r, expected %r" % (r.get("sample_path"), k, r.get(k), v))
        if r["sample_path"] in by_path:
            fail("duplicate index path %s" % r["sample_path"])
        by_path[r["sample_path"]] = r
    if [r["sample_path"] for r in index] != sorted(by_path):
        fail("index not sorted by sample_path")

    on_disk = sorted("samples/%s/%s/%s" % (did, sid, n) for n in os.listdir(sample_dir))
    if on_disk != sorted(by_path):
        fail("sample files on disk (%d) != index rows (%d)" % (len(on_disk), len(by_path)))
    other = set(os.listdir(os.path.join(data_root, "samples", did))) - {sid}
    if other:
        fail("unexpected entries under samples/%s: %s" % (did, sorted(other)))

    digests = Counter()
    total_bytes = 0
    for p, r in by_path.items():
        blob = open(os.path.join(data_root, p), "rb").read()
        if len(blob) != 2 * N:
            fail("%s: %d bytes" % (p, len(blob)))
        if hashlib.sha256(blob).hexdigest() != r["sha256"]:
            fail("%s: sha256 differs from index" % p)
        a = array("H")
        a.frombytes(blob)
        if sys.byteorder != "little":
            a.byteswap()
        if min(a) != r["min"] or max(a) != r["max"]:
            fail("%s: stored min/max %d/%d != index %r/%r" % (p, min(a), max(a), r["min"], r["max"]))
        if max(a) > pins.SCANS_PER_INTERVAL or len(set(a)) < pins.MIN_DISTINCT:
            fail("%s: out of range or degenerate" % p)
        if dip_rejects(a.tolist()):
            fail("%s: stored values fail the dip-fraction coarse-lattice test" % p)
        digests[r["sha256"]] += 1
        total_bytes += len(blob)
    dup = [d for d, n in digests.items() if n > 1]
    if dup:
        print("note: %d byte-identical sample groups across days/loops" % len(dup))

    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != sid:
        fail("manifest must declare exactly one primary series %s" % sid)
    if prim[0]["sample_count"] != len(index) or prim[0]["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d != realized %d/%d" % (
            prim[0]["sample_count"], prim[0]["total_size_bytes"], len(index), total_bytes))
    print("index/files/manifest ok samples=%d bytes=%d" % (len(index), total_bytes))
    if quick:
        return

    mainline = mainline_loops(dl)
    mainline_s = {str(x) for x in mainline}
    expected = {}
    for key in pins.RAW_KEYS:
        zpath = os.path.join(dl, pins.ARCHIVES[key][1])
        for name, data in decode_members(zpath, pins.MEMBERS[key]):
            date = pins.member_date(name)
            reader = csv.reader(io.TextIOWrapper(io.BytesIO(data), encoding="ascii", newline=""))
            del data
            header = next(reader)
            if ",".join(header) != pins.CSV_HEADER:
                fail("%s: header %r" % (name, header))
            per_loop = {}
            for row in reader:
                if row and row[0] in mainline_s:
                    per_loop.setdefault(int(row[0]), []).append(row)
            kept = select_day(per_loop, date, mainline)
            for lid, res in kept.items():
                blob = struct.pack("<%dH" % N, *res)
                expected["samples/%s/%s/%s_loop%04d.bin" % (did, sid, date, lid)] = \
                    hashlib.sha256(blob).hexdigest()
            kept_day = len(kept)
            del per_loop, kept
            print("verified day %s kept=%d" % (date, kept_day), flush=True)

    if set(expected) != set(by_path):
        miss = sorted(set(expected) - set(by_path))[:5]
        extra = sorted(set(by_path) - set(expected))[:5]
        fail("re-derived set differs: missing %s extra %s" % (miss, extra))
    bad = [p for p in expected if expected[p] != by_path[p]["sha256"]]
    if bad:
        fail("%d samples differ from re-derivation, e.g. %s" % (len(bad), bad[:3]))
    print("re-derivation ok samples=%d" % len(expected))


if __name__ == "__main__":
    main()
