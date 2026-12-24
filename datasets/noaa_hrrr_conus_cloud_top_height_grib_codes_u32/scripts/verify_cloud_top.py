#!/usr/bin/env python3
"""Independent verifier for noaa_hrrr_conus_cloud_top_height_grib_codes_u32.

usage: verify_cloud_top.py <data_root> <manifest.toml> <plan.tsv>

Re-derives every sample from the downloaded GRIB2 message with its own section
walker, a byte-table bitmap popcount and a per-value streaming bit reader (the build
decoder unpacks whole groups through big integers and integrates order-2 differences
in one pass; this one reads value by value and integrates in two cumulative passes).
Requires byte equality with the built sample and checks index fields, the pinned
lattice (template 5.3, order 2, E=-3, D=0, bitmap indicator 0), scope, value domain
and non-degeneracy.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "noaa_hrrr_conus_cloud_top_height_grib_codes_u32"
SERIES_ID = "cloud_top_hgt_codes_u32"
NX, NY = 1799, 1059
NPTS = NX * NY
EXPECTED_DAYS = 144
POP8 = [bin(i).count("1") for i in range(256)]

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print("FAIL:", msg, flush=True)


def schedule() -> list[str]:
    return [f"{y}{m:02d}{d:02d}" for y in range(2021, 2027) for m in range(1, 13) for d in (1, 15)]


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
    if int.from_bytes(buf[8:16], "big") != len(buf) or buf[7] != 2:
        raise ValueError("section 0 length/edition mismatch")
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
    if (br.p + 7) // 8 > len(sec7) or len(sec7) - (br.p + 7) // 8 >= 8:
        raise ValueError("section 7 length does not match packed payload")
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
    if u(s1, 6, 7) != 7:
        errs.append("centre != NCEP")
    if f"{u(s1, 13, 14):04d}{s1[14]:02d}{s1[15]:02d}{s1[16]:02d}{s1[17]:02d}" != date + "0000":
        errs.append("reference time != date 00:00Z")
    if u(s3, 13, 14) != 30 or u(s3, 7, 10) != NPTS or (u(s3, 31, 34), u(s3, 35, 38)) != (NX, NY):
        errs.append("grid is not template 3.30 1799x1059")
    if (u(s3, 56, 59), u(s3, 60, 63), s3[65 - 1]) != (3000000, 3000000, 0x40):
        errs.append("grid spacing/scan mode differ")
    if (u(s4, 8, 9), s4[10 - 1], s4[11 - 1], s4[18 - 1], u(s4, 19, 22), s4[23 - 1]) != (0, 3, 5, 1, 0, 3):
        errs.append("product is not template 4.0 HGT at cloud top, analysis")
    if u(s5, 10, 11) != 3:
        errs.append("DRS is not template 5.3")
    E = signmag(u(s5, 16, 17), 16)
    D = signmag(u(s5, 18, 19), 16)
    R = struct.unpack(">f", s5[11:15])[0]
    if (E, D) != (-3, 0):
        errs.append(f"E/D {E}/{D} != -3/0")
    if not math.isfinite(R):
        errs.append("R not finite")
    if s5[21 - 1] != 0 or s5[22 - 1] != 1 or s5[23 - 1] != 0 or s5[48 - 1] != 2:
        errs.append("orig type / splitting / missing mgmt / differencing order differ")
    if s6[6 - 1] != 0:
        errs.append(f"bitmap indicator {s6[5]} != 0")
    bm = s6[6:]
    if len(bm) != (NPTS + 7) // 8:
        errs.append("bitmap length")
    if errs:
        raise ValueError(f"{date}: " + "; ".join(errs))
    pop = sum(POP8[b] for b in bm)
    return {"nbits": s5[20 - 1], "npts": u(s5, 6, 9), "R": R, "E": E, "D": D,
            "extra": s5[49 - 1], "ngroups": u(s5, 32, 35), "popcount": pop}


def selftest() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import hrrr_grib2  # test-vector encoder only

    rng = random.Random(7)
    for trial in range(12):
        n = rng.choice([5, 300, 4097])
        x, v = [], rng.randint(0, 130000)
        for _ in range(n):
            if rng.random() < 0.05:
                v = rng.randint(0, 130000)
            v = max(0, v + rng.randint(-400, 400))
            x.append(v)
        order = 2 if trial % 4 else 1
        p, s7 = hrrr_grib2.encode_drs53(x, order, 3 if trial % 2 else 4, rng.randint(1, 5),
                                        rng.choice([1, 2]), rng)
        s5 = bytearray(49)
        s5[19] = p["nbits"]
        s5[31:35] = p["ngroups"].to_bytes(4, "big")
        s5[35], s5[36] = p["width_ref"], p["width_bits"]
        s5[37:41] = p["len_ref"].to_bytes(4, "big")
        s5[41] = p["len_incr"]
        s5[42:46] = p["last_len"].to_bytes(4, "big")
        s5[46], s5[47], s5[48] = p["len_bits"], order, p["extra_octets"]
        if decode(bytes(s5), s7, n) != x:
            raise SystemExit(f"verify selftest failed (trial {trial})")
    print("verify selftest ok: 12 synthetic template-5.3 round trips (codes up to ~130k)")


def main() -> int:
    data_root, manifest_path, plan_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    selftest()
    manifest = tomllib.loads(manifest_path.read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ser = series[0]

    plan = []
    for line in plan_path.read_text().splitlines()[1:]:
        if line.strip():
            d, off, ln, sha = line.split("\t")
            plan.append((d, int(off), int(ln), sha))
    dates = [p[0] for p in plan]
    if dates != schedule():
        fail("plan does not cover the 144 dates (1st/15th, 2021-01..2026-12)")

    dl = data_root / "downloads" / DATASET_ID
    msgs = {}
    for line in (dl / "messages.tsv").read_text().splitlines()[1:]:
        d, off, ln, sha, url = line.split("\t")
        msgs[d] = (int(off), int(ln), sha, url)

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    by_date = {Path(r["sample_path"]).stem: r for r in rows}
    if sorted(by_date) != dates or len(rows) != EXPECTED_DAYS:
        fail(f"index has {len(rows)} rows / dates differ from plan")

    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.stem for p in out_dir.glob("*.bin"))
    if on_disk != dates:
        fail("sample files on disk differ from plan dates")

    total_bytes = 0
    total_vals = 0
    above_total = 0
    digests = set()
    nbits_seen, extra_seen, r_seen = set(), set(), []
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
            if info["popcount"] != info["npts"]:
                raise ValueError(f"bitmap popcount {info['popcount']} != npts {info['npts']}")
            vals = decode(secs[5], secs[7], info["npts"])
        except ValueError as exc:
            fail(f"{d}: {exc}")
            continue
        nbits_seen.add(info["nbits"])
        extra_seen.add(info["extra"])
        r_seen.append(info["R"])
        n = len(vals)
        lo, hi = min(vals), max(vals)
        if n != info["npts"] or lo < 0 or hi >= (1 << info["nbits"]) or hi > 0xFFFFFFFF:
            fail(f"{d}: count {n} or values ({lo}..{hi}) outside 0..2^{info['nbits']}-1")
            continue
        expect = struct.pack(f"<{n}I", *vals)
        r = by_date.get(d)
        if r is None:
            continue
        sample = (data_root / r["sample_path"]).read_bytes()
        if sample != expect:
            fail(f"{d}: built sample differs from independent decode")
        counts: dict[int, int] = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        top = max(counts.values()) / n
        above = sum(c for v, c in counts.items() if v > 0xFFFF)
        above_total += above
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * n,
            "value_count": n, "grib_npts": info["npts"], "grib_bitmap_popcount": info["popcount"],
            "min": lo, "max": hi, "distinct_codes": len(counts),
            "grib_reference_value_R": info["R"], "grib_binary_scale_E": -3, "grib_decimal_scale_D": 0,
            "grib_group_reference_bits": info["nbits"], "grib_extra_descriptor_octets": info["extra"],
            "source_byte_offset": off, "source_byte_length": ln, "source_message_sha256": got_sha,
            "sample_sha256": hashlib.sha256(expect).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{d}.bin",
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{d}: index {k}={r.get(k)!r} expected {v!r}")
        if n < 1000 or hi <= lo or len(counts) < 1000:
            fail(f"{d}: degenerate field ({n} values, {len(counts)} distinct codes)")
        if hi <= 0xFFFF:
            fail(f"{d}: max code {hi} never uses the upper 16 bits")
        if top >= 0.80:
            fail(f"{d}: a single code covers {top:.3f} of the field")
        if info["R"] + hi / 8.0 >= 30000.0 or not (-1000.0 < info["R"] < 5000.0):
            fail(f"{d}: implausible heights (R {info['R']}, max code {hi})")
        dg = hashlib.sha256(expect).digest()
        if dg in digests:
            fail(f"{d}: duplicate sample")
        digests.add(dg)
        total_bytes += len(sample)
        total_vals += n
        print(f"ok {d} R={info['R']:.3f} npts={n} nbits={info['nbits']} max={hi} distinct={len(counts)} "
              f"above65535={above / n:.4f}", flush=True)

    if ser.get("sample_count") != len(rows) or ser.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/{ser.get('total_size_bytes')} "
             f"!= realized {len(rows)}/{total_bytes}")
    if (ser.get("numeric_kind"), ser.get("bit_width"), ser.get("endianness")) != ("uint", 32, "little"):
        fail("manifest numeric type mismatch")
    if total_vals:
        share = above_total / total_vals
        print(f"values={total_vals} share_above_65535={share:.4f} nbits={sorted(nbits_seen)} "
              f"extra_octets={sorted(extra_seen)} R_range={min(r_seen):.3f}..{max(r_seen):.3f}")
        if share < 0.05:
            fail(f"only {share:.4f} of codes exceed 65535; the uint32 container would be hollow")
    if failures:
        print(f"verify FAILED with {len(failures)} problem(s)")
        return 1
    print(f"verify ok: {len(rows)} samples, {total_bytes} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
