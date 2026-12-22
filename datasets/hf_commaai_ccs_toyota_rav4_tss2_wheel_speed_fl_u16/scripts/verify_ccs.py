#!/usr/bin/env python3
"""Independent verifier for hf_commaai_ccs_toyota_rav4_tss2_wheel_speed_fl_u16.

Shares no decoding code with ccs_wheel.py / capnp_rlog.py:
  * re-derives the segment selection from database.json and compares it with
    segments.tsv;
  * re-decompresses every rlog (zstd CLI-independent: stdlib compression.zstd)
    and re-walks Cap'n Proto with a separate word-array implementation;
  * re-applies the keep/drop rule, compares every sample byte-for-byte,
    reconciles samples.jsonl, ingest_stats.json and manifest.toml totals,
    and rejects constant, out-of-range, duplicate or under-floor output.
"""

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
from compression import zstd

DATASET_ID = "hf_commaai_ccs_toyota_rav4_tss2_wheel_speed_fl_u16"
SERIES_ID = "rav4_tss2_wheel_speed_fl_u16"
DB_SHA = "aa7b9a1691223074cc98da41b4f3b49c3730bfff7477cbd218c511e90f9252e2"
SALT = "openzl-ccs-rav4-tss2-fl-v1:"
PER_DEVICE = 10
FILL_CODE = 6767


def fail(msg):
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def file_sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# --- independent Cap'n Proto walk -------------------------------------------

class Msg:
    def __init__(self, segments):
        self.raw = segments  # list of bytes objects
        self.w = [memoryview(s).cast("Q") for s in segments]

    def follow(self, si, wi):
        """Return (segment, start_word, descriptor_word) or None."""
        ptr = self.w[si][wi]
        if not ptr:
            return None
        if ptr & 3 == 2:
            seg = ptr >> 32
            land = (ptr >> 3) & ((1 << 29) - 1)
            if (ptr >> 2) & 1 == 0:
                inner = self.w[seg][land]
                return self._rel(seg, land, inner)
            first = self.w[seg][land]
            desc = self.w[seg][land + 1]
            return (first >> 32, (first >> 3) & ((1 << 29) - 1), desc)
        return self._rel(si, wi, ptr)

    @staticmethod
    def _rel(si, wi, ptr):
        off = (ptr >> 2) & ((1 << 30) - 1)
        if off >= 1 << 29:
            off -= 1 << 30
        return (si, wi + 1 + off, ptr)


def split_messages(raw):
    pos = 0
    total = len(raw)
    while pos < total:
        (cnt,) = struct.unpack_from("<I", raw, pos)
        cnt += 1
        sizes = struct.unpack_from("<%dI" % cnt, raw, pos + 4)
        body = pos + 4 + 4 * cnt
        if body % 8:
            body += 4
        segs = []
        for s in sizes:
            end = body + 8 * s
            if end > total:
                fail("truncated capnp message")
            segs.append(raw[body:end])
            body = end
        yield Msg(segs)
        pos = body


def wheel_codes(raw):
    """Return (codes, bad_len, platform_hits) for src-0 0xAA frames."""
    codes = []
    bad = 0
    hits = 0
    needle = b"TOYOTA_RAV4_TSS2\x00"
    for m in split_messages(raw):
        r = m.follow(0, 0)
        if r is None:
            continue
        si, wi, d = r
        ndata = (d >> 32) & 0xFFFF
        nptr = d >> 48
        which = (m.w[si][wi + 1] & 0xFFFF) if ndata >= 2 else 0
        if which == 67:  # carParams
            for seg in m.raw:
                k = seg.find(needle)
                while k >= 0:
                    if k % 8 == 0:
                        hits += 1
                    k = seg.find(needle, k + 1)
            continue
        if which != 4 or nptr == 0:  # Event.can
            continue
        lr = m.follow(si, wi + ndata)
        if lr is None:
            continue
        ls, lw, ld = lr
        if (ld >> 32) & 7 != 7:
            fail("Event.can is not a composite list")
        tag = m.w[ls][lw]
        n = (tag >> 2) & ((1 << 30) - 1)
        edata = (tag >> 32) & 0xFFFF
        eptr = tag >> 48
        step = edata + eptr
        words = m.w[ls]
        for k in range(n):
            e = lw + 1 + k * step
            first = words[e]
            if first & 0xFFFFFFFF != 0xAA or (first >> 48) & 0xFF != 0:
                continue
            dr = m.follow(ls, e + edata)
            if dr is None:
                bad += 1
                continue
            ds, dw, dd = dr
            if (dd >> 32) & 7 != 2:
                fail("CanData.dat is not a byte list")
            length = dd >> 35
            if length != 8:
                bad += 1
                continue
            b = m.raw[ds][8 * dw:8 * dw + 8]
            codes.append(int.from_bytes(b[2:4], "big") & 0x7FFF)
    return codes, bad, hits


def keep_rule(codes, bad, hits):
    n = len(codes)
    if hits == 0:
        return "drop_no_platform_carparams"
    if bad * 100 > (n + bad):
        return "drop_bad_frames"
    if n < 1000:
        return "drop_below_1000_values"
    if codes.count(FILL_CODE) * 5 >= 4 * n:
        return "drop_standstill_ge_80pct"
    if len(set(codes)) == 1:
        return "drop_constant"
    return "keep"


def reselect(db_path):
    if file_sha(db_path) != DB_SHA:
        fail("database.json sha256 mismatch")
    entries = json.load(open(db_path, "rb"))["TOYOTA_RAV4_TSS2"]
    routes = {}
    for e in entries:
        dev, route, seg, tail = e.split("/")
        if tail != "s":
            fail(f"bad entry {e}")
        k = hashlib.sha256((SALT + e).encode()).hexdigest()
        if (dev, route) not in routes or k < routes[(dev, route)][0]:
            routes[(dev, route)] = (k, f"{dev}/{route}/{seg}")
    bydev = {}
    for (dev, _r), v in routes.items():
        bydev.setdefault(dev, []).append(v)
    out = []
    for dev in bydev:
        out += [p for _k, p in sorted(bydev[dev])[:PER_DEVICE]]

    def order(p):
        d, r, s = p.split("/")
        return (d, r, int(s))
    return sorted(out, key=order)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()

    lines = open(a.plan).read().splitlines()
    if lines[0] != "segment\tsize_bytes\tsha256":
        fail("segments.tsv header")
    plan = [ln.split("\t") for ln in lines[1:]]
    if [p[0] for p in plan] != reselect(os.path.join(a.downloads, "small", "database.json")):
        fail("segments.tsv differs from the re-derived selection")

    index = [json.loads(ln) for ln in open(a.index)]
    by_seg = {r["source_segment"]: r for r in index}
    if len(by_seg) != len(index):
        fail("duplicate source_segment rows in index")
    series_dir = os.path.join(a.samples_dir, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(series_dir) if f.endswith(".bin"))
    if len(on_disk) != len(index):
        fail(f"{len(on_disk)} sample files on disk vs {len(index)} index rows")

    verdicts = {}
    hashes = set()
    total_bytes = 0
    total_values = 0
    counts = []
    fill_total = 0
    for seg, size, sha in plan:
        rl = os.path.join(a.downloads, "rlogs", seg, "rlog.zst")
        if os.path.getsize(rl) != int(size) or file_sha(rl) != sha:
            fail(f"rlog {seg} size/sha256 mismatch")
        codes, bad, hits = wheel_codes(zstd.decompress(open(rl, "rb").read()))
        v = keep_rule(codes, bad, hits)
        verdicts[v] = verdicts.get(v, 0) + 1
        if v != "keep":
            if seg in by_seg:
                fail(f"dropped segment {seg} ({v}) present in index")
            continue
        row = by_seg.get(seg)
        if row is None:
            fail(f"kept segment {seg} missing from index")
        expect = b"".join(c.to_bytes(2, "little") for c in codes)
        path = os.path.join(a.data_root, row["sample_path"])
        got = open(path, "rb").read()
        if got != expect:
            fail(f"sample bytes differ for {seg}")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(got), "value_count": len(codes),
            "min": min(codes), "max": max(codes), "source_rlog_sha256": sha,
            "sha256": hashlib.sha256(got).hexdigest(),
        }
        for k, want in checks.items():
            if row.get(k) != want:
                fail(f"index field {k} for {seg}: {row.get(k)!r} != {want!r}")
        if max(codes) > 0x7FFF or len(set(codes)) < 2:
            fail(f"degenerate or out-of-range sample {seg}")
        if checks["sha256"] in hashes:
            fail(f"duplicate sample payload {seg}")
        hashes.add(checks["sha256"])
        total_bytes += len(got)
        total_values += len(codes)
        counts.append(len(codes))
        fill_total += codes.count(FILL_CODE)

    counts.sort()
    median = counts[len(counts) // 2]
    if total_values < 10000 or median < 1000:
        fail("below acceptance floor")
    stats = json.load(open(a.stats))
    if stats["verdicts"] != dict(sorted(verdicts.items())):
        fail(f"verdict counts {verdicts} differ from build stats {stats['verdicts']}")
    if stats["kept_samples"] != len(index) or stats["total_bytes"] != total_bytes:
        fail("build stats totals differ")
    man = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series")
    s = prim[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")
    if (s["numeric_kind"], s["bit_width"], s["endianness"]) != ("uint", 16, "little"):
        fail("manifest dtype mismatch")
    print(json.dumps({
        "verified_samples": len(index), "total_values": total_values,
        "total_bytes": total_bytes, "median_values": median,
        "verdicts": verdicts, "aggregate_6767_fraction": round(fill_total / total_values, 4),
    }, sort_keys=True))
    print("verify OK")


if __name__ == "__main__":
    main()
