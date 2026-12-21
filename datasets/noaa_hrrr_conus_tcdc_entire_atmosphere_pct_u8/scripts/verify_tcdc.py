#!/usr/bin/env python3
"""Independent verifier for noaa_hrrr_conus_tcdc_entire_atmosphere_pct_u8.

usage: verify_tcdc.py <data_root> <manifest.toml> <plan.tsv>

Re-derives every sample from the downloaded GRIB2 message with its own section
walker and a per-value streaming bit reader (the build decoder unpacks whole groups
through big integers and integrates order-2 differences in one pass; this one reads
value by value and integrates in two cumulative passes). Requires byte equality with
the built sample and checks index fields, scope (pinned date grid recomputed here),
value domain 0..100, fill (no code may cover 80% or more of a field) and
non-degeneracy.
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

DATASET_ID = "noaa_hrrr_conus_tcdc_entire_atmosphere_pct_u8"
SERIES_ID = "tcdc_entire_atmosphere_pct_u8"
NX, NY = 1799, 1059
NPTS = NX * NY
GRID = [(datetime.date(2024, 1, 1) + datetime.timedelta(days=4 * k)).strftime("%Y%m%d") for k in range(92)]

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
    if int.from_bytes(buf[8:16], "big") != len(buf) or buf[7] != 2 or buf[6] != 0:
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
        # two cumulative passes: second differences -> first differences -> values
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
    if f"{u(s1, 13, 14):04d}{s1[14]:02d}{s1[15]:02d}{s1[16]:02d}" != date + "18":
        errs.append("reference time != date 18Z")
    if u(s3, 13, 14) != 30 or u(s3, 7, 10) != NPTS or (u(s3, 31, 34), u(s3, 35, 38)) != (NX, NY):
        errs.append("grid is not template 3.30 1799x1059")
    if (u(s3, 56, 59), u(s3, 60, 63), s3[65 - 1]) != (3000000, 3000000, 0x40):
        errs.append("grid spacing/scan mode differ")
    if u(s4, 8, 9) != 0 or (s4[10 - 1], s4[11 - 1], s4[18 - 1], u(s4, 19, 22), s4[23 - 1], s4[29 - 1]) != (6, 1, 1, 0, 10, 255):
        errs.append("product is not 4.0 TCDC (6/1) entire-atmosphere (10/255) analysis")
    if u(s5, 10, 11) != 3 or u(s5, 6, 9) != NPTS:
        errs.append("DRS is not 5.3 over all points")
    if struct.unpack(">f", s5[11:15])[0] != 0.0 or u(s5, 16, 17) != 0 or u(s5, 18, 19) != 0:
        errs.append("R/E/D != 0/0/0")
    if s5[22 - 1] != 1 or s5[23 - 1] != 0 or s5[48 - 1] != 2 or s5[49 - 1] != 2:
        errs.append("group splitting / missing mgmt / differencing order / extra octets differ")
    if s6[6 - 1] != 255:
        errs.append("bitmap present")
    if errs:
        raise ValueError(f"{date}: " + "; ".join(errs))
    return {"nbits": s5[20 - 1], "ngroups": u(s5, 32, 35)}


def selftest() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import hrrr_tcdc_grib2 as hrrr_grib2  # test-vector encoder only

    rng = random.Random(7)
    for trial in range(12):
        n = rng.choice([5, 300, 4097])
        x, v = [], 0
        for _ in range(n):
            v = max(0, min(100, v + rng.randint(-20, 20))) if rng.random() > 0.15 else rng.choice([0, 100])
            x.append(v)
        order = 2 if trial % 4 else 1
        p, s7 = hrrr_grib2.encode_drs53(x, order, 4, rng.randint(1, 5), rng.choice([1, 2]), rng)
        s5 = bytearray(49)
        s5[19] = p["nbits"]
        s5[31:35] = p["ngroups"].to_bytes(4, "big")
        s5[35], s5[36] = p["width_ref"], p["width_bits"]
        s5[37:41] = p["len_ref"].to_bytes(4, "big")
        s5[41] = p["len_incr"]
        s5[42:46] = p["last_len"].to_bytes(4, "big")
        s5[46], s5[47], s5[48] = p["len_bits"], order, 4
        if decode(bytes(s5), s7, n) != x:
            raise SystemExit(f"verify selftest failed (trial {trial})")
    print("verify selftest ok: 12 synthetic template-5.3 round trips")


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
        fail("plan rows are not exactly every 4th day from 2024-01-01 (92 days)")
    dates = [p[0] for p in plan]
    print(f"plan: {len(plan)} present days, {len(missing)} missing upstream {missing}")

    dl = data_root / "downloads" / DATASET_ID
    msgs = {}
    for line in (dl / "messages.tsv").read_text().splitlines()[1:]:
        d, off, ln, sha, url = line.split("\t")
        msgs[d] = (int(off), int(ln), sha, url)

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    by_date = {}
    for r in rows:
        by_date[Path(r["sample_path"]).stem] = r
    if sorted(by_date) != dates or len(rows) != len(plan):
        fail(f"index has {len(rows)} rows / dates differ from plan")

    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.stem for p in out_dir.glob("*.bin"))
    if on_disk != dates:
        fail("sample files on disk differ from plan dates")

    total_bytes = 0
    digests = set()
    nbits_seen = set()
    zero_fracs, over_fracs, tops = [], [], []
    hist_all = [0] * 101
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
            vals = decode(secs[5], secs[7], NPTS)
        except ValueError as exc:
            fail(f"{d}: {exc}")
            continue
        nbits_seen.add(info["nbits"])
        lo, hi = min(vals), max(vals)
        if lo < 0 or hi > 100:
            fail(f"{d}: values outside 0..100 percent ({lo}..{hi})")
            continue
        expect = bytes(vals)
        r = by_date.get(d)
        if r is None:
            continue
        sample = (data_root / r["sample_path"]).read_bytes()
        if sample != expect:
            fail(f"{d}: built sample differs from independent decode")
        counts: dict[int, int] = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        top = max(counts.values()) / NPTS
        zf = counts.get(0, 0) / NPTS
        of = counts.get(100, 0) / NPTS
        zero_fracs.append(zf)
        over_fracs.append(of)
        tops.append(top)
        for k, c in counts.items():
            hist_all[k] += c
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": NPTS,
            "value_count": NPTS, "min": lo, "max": hi, "distinct_codes": len(counts),
            "source_byte_offset": off, "source_byte_length": ln, "source_message_sha256": got_sha,
            "grib_group_reference_bits": info["nbits"],
            "sample_sha256": hashlib.sha256(expect).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{d}.bin",
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{d}: index {k}={r.get(k)!r} expected {v!r}")
        if hi <= lo or len(counts) < 50 or (lo, hi) != (0, 100):
            fail(f"{d}: degenerate field ({len(counts)} distinct codes, range {lo}..{hi})")
        if top >= 0.80:
            fail(f"{d}: a single code covers {top:.3f} of the field")
        dg = hashlib.sha256(expect).digest()
        if dg in digests:
            fail(f"{d}: duplicate sample")
        digests.add(dg)
        total_bytes += len(sample)
        print(f"ok {d} nbits={info['nbits']} distinct={len(counts)} clear={zf:.4f} overcast={of:.4f} top={top:.4f}",
              flush=True)

    if ser.get("sample_count") != len(rows) or ser.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/{ser.get('total_size_bytes')} "
             f"!= realized {len(rows)}/{total_bytes}")
    if (ser.get("numeric_kind"), ser.get("bit_width"), ser.get("endianness")) != ("uint", 8, "little"):
        fail("manifest numeric type mismatch")
    if len(rows) < 80:
        fail(f"only {len(rows)} samples realized")
    if zero_fracs:
        tot = sum(hist_all)
        print(f"clear (0) fraction range {min(zero_fracs):.4f}..{max(zero_fracs):.4f}; "
              f"overcast (100) fraction range {min(over_fracs):.4f}..{max(over_fracs):.4f}; "
              f"max top-code fraction {max(tops):.4f}; nbits values {sorted(nbits_seen)}")
        print("pooled histogram share: 0=%.4f 50=%.4f 97-99=%.4f 100=%.4f 1-99=%.4f" % (
            hist_all[0] / tot, hist_all[50] / tot, sum(hist_all[97:100]) / tot, hist_all[100] / tot,
            sum(hist_all[1:100]) / tot))
    if failures:
        print(f"verify FAILED with {len(failures)} problem(s)")
        return 1
    print(f"verify ok: {len(rows)} samples, {total_bytes} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
