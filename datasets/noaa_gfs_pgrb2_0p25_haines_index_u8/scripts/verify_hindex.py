#!/usr/bin/env python3
"""Independent verifier for noaa_gfs_pgrb2_0p25_haines_index_u8.

usage: verify_hindex.py <data_root> <manifest.toml> <plan.tsv>

Re-derives every sample from the downloaded GRIB2 message with its own section
walker, a per-value streaming bit reader, a two-pass order-2 integrator and a
string-based bitmap expansion (the build decoder unpacks whole groups through big
integers, integrates in one pass and scatters with bit masks). Requires byte
equality with the built sample and checks index fields, scope (pinned date grid
recomputed here), value domain {2..6, 255}, that 255 sits exactly on bitmap-off
cells, fill (no code may cover 80% or more of a grid), class diversity and
duplicates, plus manifest totals.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import random
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "noaa_gfs_pgrb2_0p25_haines_index_u8"
SERIES_ID = "haines_index_class_u8"
NI, NJ = 1440, 721
NPTS = NI * NJ
SENT = 255


def grid_dates() -> list[str]:
    out, d = [], datetime.date(2021, 4, 1)
    while d <= datetime.date(2025, 12, 31):
        out.append(d.strftime("%Y%m%d"))
        d += datetime.timedelta(days=10)
    return out


GRID = grid_dates()
failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print("FAIL:", msg, flush=True)


class Bits:
    def __init__(self, data: bytes, byte_pos: int):
        self.d = data
        self.p = byte_pos * 8

    def read(self, n: int) -> int:
        if n == 0:
            return 0
        p = self.p
        b0 = p >> 3
        b1 = (p + n + 7) >> 3
        v = int.from_bytes(self.d[b0:b1], "big") >> (b1 * 8 - p - n)
        self.p = p + n
        return v & ((1 << n) - 1)

    def align(self) -> None:
        self.p = (self.p + 7) & ~7


def signmag(v: int, nbits: int) -> int:
    return -(v - (1 << (nbits - 1))) if v >> (nbits - 1) else v


def walk(buf: bytes) -> dict[int, bytes]:
    if buf[:4] != b"GRIB" or buf[-4:] != b"7777":
        raise ValueError("bad GRIB framing")
    if int.from_bytes(buf[8:16], "big") != len(buf) or buf[7] != 2 or buf[6] != 2:
        raise ValueError("section 0 length/edition/discipline mismatch")
    secs: dict[int, bytes] = {}
    p = 16
    while buf[p:p + 4] != b"7777":
        ln = int.from_bytes(buf[p:p + 4], "big")
        num = buf[p + 4]
        if num in secs or ln < 5:
            raise ValueError(f"repeated or bad section {num}")
        secs[num] = buf[p:p + ln]
        p += ln
    if p != len(buf) - 4 or sorted(secs) != [1, 3, 4, 5, 6, 7]:
        raise ValueError(f"unexpected sections {sorted(secs)}")
    return secs


def decode(sec5: bytes, sec7: bytes, npts: int) -> list[int]:
    """Template 5.3 decode, octet numbers per WMO GRIB2 table (1-based)."""
    g = lambda a, b: int.from_bytes(sec5[a - 1:b], "big")  # noqa: E731
    nbits = sec5[20 - 1]
    ng = g(32, 35)
    wref, wbits = sec5[36 - 1], sec5[37 - 1]
    lref, linc, last, lbits = g(38, 41), sec5[42 - 1], g(43, 46), sec5[47 - 1]
    order, nbx = sec5[48 - 1], sec5[49 - 1]
    br = Bits(sec7, 5)
    first = [signmag(br.read(8 * nbx), 8 * nbx) for _ in range(order)]
    hmin = signmag(br.read(8 * nbx), 8 * nbx)
    refs = [br.read(nbits) for _ in range(ng)]
    br.align()
    wid = [wref + br.read(wbits) for _ in range(ng)]
    br.align()
    lng = [lref + linc * br.read(lbits) for _ in range(ng)]
    br.align()
    lng[-1] = last
    if sum(lng) != npts:
        raise ValueError(f"group lengths sum {sum(lng)} != {npts}")
    raw: list[int] = []
    for r, w, ln in zip(refs, wid, lng):
        for _ in range(ln):
            raw.append(r + br.read(w))
    if order == 2:
        out = [first[0], first[1]]
        e = first[1] - first[0]
        x = first[1]
        for i in range(2, npts):
            e += raw[i] + hmin
            x += e
            out.append(x)
    elif order == 1:
        out = [first[0]]
        x = first[0]
        for i in range(1, npts):
            x += raw[i] + hmin
            out.append(x)
    else:
        raise ValueError(f"order {order}")
    return out


def check_layout(secs: dict[int, bytes], date: str) -> dict:
    s1, s3, s4, s5, s6 = secs[1], secs[3], secs[4], secs[5], secs[6]
    u = lambda s, a, b: int.from_bytes(s[a - 1:b], "big")  # noqa: E731
    errs = []
    if (u(s1, 6, 7), u(s1, 8, 9)) != (7, 0):
        errs.append("centre/subcentre != NCEP 7/0")
    if f"{u(s1, 13, 14):04d}{s1[14]:02d}{s1[15]:02d}{s1[16]:02d}{s1[17]:02d}" != date + "0000":
        errs.append("reference time != date 00Z")
    if (s1[20 - 1], s1[21 - 1]) != (0, 1):
        errs.append("not an operational forecast product")
    if u(s3, 13, 14) != 0 or u(s3, 7, 10) != NPTS or (u(s3, 31, 34), u(s3, 35, 38)) != (NI, NJ):
        errs.append("grid is not template 3.0 1440x721")
    if (u(s3, 47, 50), u(s3, 51, 54), u(s3, 64, 67), u(s3, 68, 71), s3[72 - 1]) != (90000000, 0, 250000, 250000, 0):
        errs.append("grid origin/spacing/scan mode differ")
    if u(s4, 8, 9) != 0 or (s4[10 - 1], s4[11 - 1], s4[12 - 1], s4[14 - 1], s4[18 - 1], u(s4, 19, 22), s4[23 - 1], s4[29 - 1]) \
            != (4, 2, 2, 96, 1, 24, 1, 255):
        errs.append("product is not 4.0 Haines Index (2/4/2) GFS 24 h forecast at the surface")
    if u(s5, 10, 11) != 3:
        errs.append("DRS is not 5.3")
    if struct.unpack(">f", s5[11:15])[0] != 2.0 or u(s5, 16, 17) != 0 or u(s5, 18, 19) != 0:
        errs.append("R/E/D != 2/0/0")
    if s5[22 - 1] != 1 or s5[23 - 1] != 0 or s5[48 - 1] != 2 or s5[49 - 1] != 1:
        errs.append("group splitting / missing mgmt / differencing order / extra octets differ")
    if s6[6 - 1] != 0 or len(s6) != 6 + NPTS // 8:
        errs.append("no explicit full-grid bitmap")
    if errs:
        raise ValueError(f"{date}: " + "; ".join(errs))
    return {"nbits": s5[20 - 1], "npts": u(s5, 6, 9)}


def expand_bitmap(bm: bytes) -> str:
    return "".join(format(b, "08b") for b in bm)


def selftest() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gfs_hindex_grib2 as enc  # test-vector encoder only

    rng = random.Random(7)
    for trial in range(12):
        n = rng.choice([5, 300, 4097])
        x, v = [], 0
        for _ in range(n):
            if rng.random() < 0.1:
                v = rng.randint(0, 4)
            x.append(v)
        order = 2 if trial % 4 else 1
        p, s7 = enc.encode_drs53(x, order, 1, rng.randint(1, 5), rng.choice([1, 2]), rng)
        s5 = bytearray(49)
        s5[19] = p["nbits"]
        s5[31:35] = p["ngroups"].to_bytes(4, "big")
        s5[35], s5[36] = p["width_ref"], p["width_bits"]
        s5[37:41] = p["len_ref"].to_bytes(4, "big")
        s5[41] = p["len_incr"]
        s5[42:46] = p["last_len"].to_bytes(4, "big")
        s5[46], s5[47], s5[48] = p["len_bits"], order, 1
        if decode(bytes(s5), s7, n) != x:
            raise SystemExit(f"verify selftest failed (trial {trial})")
    if expand_bitmap(b"\x80\x01") != "1000000000000001":
        raise SystemExit("verify selftest failed (bitmap expansion)")
    print("verify selftest ok: 12 synthetic template-5.3 round trips, bitmap expansion")


def main() -> int:
    data_root, manifest_path, plan_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    selftest()
    manifest = tomllib.loads(manifest_path.read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ser = series[0]

    plan, grid_seen, missing = [], [], []
    for line in plan_path.read_text().splitlines()[1:]:
        if not line.strip() or line.startswith("#"):
            continue
        d, off, ln, sha = line.split("\t")
        grid_seen.append(d)
        if off == "missing":
            missing.append(d)
            continue
        plan.append((d, int(off), int(ln), sha))
    if grid_seen != GRID:
        fail("plan rows are not exactly every 10th day from 2021-04-01 to 2025-12-31")
    dates = [p[0] for p in plan]
    print(f"plan: {len(plan)} present days, {len(missing)} missing upstream {missing}")

    dl = data_root / "downloads" / DATASET_ID
    msgs = {}
    for line in (dl / "messages.tsv").read_text().splitlines()[1:]:
        d, off, ln, sha, url = line.split("\t")
        msgs[d] = (int(off), int(ln), sha, url)

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    by_date = {Path(r["sample_path"]).stem: r for r in rows}
    if sorted(by_date) != dates or len(rows) != len(plan):
        fail(f"index has {len(rows)} rows / dates differ from plan")

    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.stem for p in out_dir.glob("*.bin"))
    if on_disk != dates:
        fail("sample files on disk differ from plan dates")

    total_bytes = 0
    digests = set()
    nbits_seen = set()
    on_counts, tops = [], []
    pooled = [0] * 256
    bitmaps = set()
    for d, off, ln, sha in plan:
        src = dl / "grib" / f"{d}.grib2"
        buf = src.read_bytes()
        got_sha = hashlib.sha256(buf).hexdigest()
        if len(buf) != ln or (sha != "-" and got_sha != sha) or msgs.get(d, (0, 0, ""))[2] != got_sha:
            fail(f"{d}: source message size/sha mismatch")
            continue
        try:
            secs = walk(buf)
            info = check_layout(secs, d)
            vals = decode(secs[5], secs[7], info["npts"])
        except ValueError as exc:
            fail(f"{d}: {exc}")
            continue
        nbits_seen.add(info["nbits"])
        bits = expand_bitmap(secs[6][6:])
        if bits.count("1") != info["npts"]:
            fail(f"{d}: bitmap-on count {bits.count('1')} != section 5 points {info['npts']}")
            continue
        it = iter(vals)
        expect = bytes(2 + next(it) if c == "1" else SENT for c in bits)
        classes = [2 + v for v in vals]
        if min(classes) < 2 or max(classes) > 6:
            fail(f"{d}: Haines classes outside 2..6 ({min(classes)}..{max(classes)})")
            continue
        r = by_date.get(d)
        if r is None:
            continue
        sample = (data_root / r["sample_path"]).read_bytes()
        if sample != expect:
            fail(f"{d}: built sample differs from independent decode")
        counts = [0] * 256
        for v in expect:
            counts[v] += 1
        present = {v for v in range(256) if counts[v]}
        if not present <= {2, 3, 4, 5, 6, SENT}:
            fail(f"{d}: unexpected codes {sorted(present - {2, 3, 4, 5, 6, SENT})}")
        if counts[SENT] != NPTS - info["npts"]:
            fail(f"{d}: sentinel count {counts[SENT]} != bitmap-off count {NPTS - info['npts']}")
        top = max(counts) / NPTS
        tops.append(top)
        on_counts.append(info["npts"])
        for k in range(256):
            pooled[k] += counts[k]
        bm_sha = hashlib.sha256(secs[6][6:]).hexdigest()
        bitmaps.add(bm_sha)
        n_classes = len(present - {SENT})
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": NPTS,
            "value_count": NPTS, "min": min(present), "max": SENT, "distinct_classes": n_classes,
            "class_min": min(present), "class_max": max(present - {SENT}),
            "bitmap_on_count": info["npts"], "bitmap_sha256": bm_sha,
            "source_byte_offset": off, "source_byte_length": ln, "source_message_sha256": got_sha,
            "grib_group_reference_bits": info["nbits"],
            "class_counts": {str(c): counts[c] for c in range(2, 7)},
            "sample_sha256": hashlib.sha256(expect).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{d}.bin",
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{d}: index {k}={r.get(k)!r} expected {v!r}")
        if n_classes < 4:
            fail(f"{d}: degenerate field ({n_classes} Haines classes)")
        if top >= 0.80:
            fail(f"{d}: a single code covers {top:.3f} of the grid")
        dg = hashlib.sha256(expect).digest()
        if dg in digests:
            fail(f"{d}: duplicate sample")
        digests.add(dg)
        total_bytes += len(sample)
        print(f"ok {d} nbits={info['nbits']} on={info['npts']} classes={n_classes} "
              + " ".join(f"{c}:{counts[c] / info['npts']:.3f}" for c in range(2, 7))
              + f" sentinel={counts[SENT] / NPTS:.4f}", flush=True)

    if ser.get("sample_count") != len(rows) or ser.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/{ser.get('total_size_bytes')} "
             f"!= realized {len(rows)}/{total_bytes}")
    if (ser.get("numeric_kind"), ser.get("bit_width"), ser.get("endianness")) != ("uint", 8, "little"):
        fail("manifest numeric type mismatch")
    if len(rows) < 150:
        fail(f"only {len(rows)} samples realized")
    if on_counts:
        tot = sum(pooled)
        land = tot - pooled[SENT]
        print(f"bitmap-on count range {min(on_counts)}..{max(on_counts)}; distinct bitmaps {len(bitmaps)}; "
              f"max top-code fraction {max(tops):.4f}; nbits values {sorted(nbits_seen)}")
        print("pooled: sentinel=%.4f; land share " % (pooled[SENT] / tot)
              + " ".join(f"{c}={pooled[c] / land:.4f}" for c in range(2, 7)))
    if failures:
        print(f"verify FAILED with {len(failures)} problem(s)")
        return 1
    print(f"verify ok: {len(rows)} samples, {total_bytes} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
