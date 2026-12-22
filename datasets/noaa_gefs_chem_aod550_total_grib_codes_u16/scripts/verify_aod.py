#!/usr/bin/env python3
"""Independent verifier for noaa_gefs_chem_aod550_total_grib_codes_u16.

usage: verify_aod.py <data_root> <manifest.toml> <plan.tsv>

Re-derives every sample from the downloaded GRIB2 message with its own section
walker and a per-value streaming bit reader (the build decoder unpacks whole groups
through big integers and integrates order-2 differences in one pass; this one reads
value by value and integrates in two cumulative passes). Requires byte equality with
the built sample and checks index fields, scope, value domain and non-degeneracy.
"""
from __future__ import annotations

import hashlib
import json
import random
import struct
import sys
import tomllib
from datetime import date as _date, timedelta
from pathlib import Path

DATASET_ID = "noaa_gefs_chem_aod550_total_grib_codes_u16"
SERIES_ID = "aod550_total_codes_u16"
NX, NY = 1440, 721
NPTS = NX * NY
EXPECTED_DAYS = 128
STRIDE_START = "20210101"
STRIDE_DAYS = 5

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
    if f"{u(s1, 13, 14):04d}{s1[14]:02d}{s1[15]:02d}{s1[16]:02d}{s1[17]:02d}" != date + "0000":
        errs.append("reference time != date 00Z")
    if len(s3) != 72 or u(s3, 13, 14) != 0 or u(s3, 7, 10) != NPTS or (u(s3, 31, 34), u(s3, 35, 38)) != (NX, NY):
        errs.append("grid is not template 3.0 1440x721")
    # La1, Lo1 (octets 47-54), La2, Lo2 (56-63, La2 sign-magnitude), Di, Dj, scan mode
    if (u(s3, 47, 50), u(s3, 51, 54), u(s3, 56, 59), u(s3, 60, 63)) != (90000000, 0, 0x80000000 | 90000000, 359750000):
        errs.append("grid corners differ")
    if (u(s3, 64, 67), u(s3, 68, 71), s3[72 - 1]) != (250000, 250000, 0):
        errs.append("grid spacing/scan mode differ")
    if len(s4) != 58 or u(s4, 6, 7) != 0 or u(s4, 8, 9) != 48:
        errs.append("product template is not 4.48")
    if (s4[10 - 1], s4[11 - 1], u(s4, 12, 13)) != (20, 102, 62000):
        errs.append("product is not total-aerosol optical thickness (20/102, aerosol 62000)")
    if (s4[25 - 1], s4[26 - 1], u(s4, 27, 30), s4[31 - 1], u(s4, 32, 35)) != (7, 9, 545, 9, 565):
        errs.append("wavelength interval is not 545-565 nm")
    if (s4[14 - 1], s4[15 - 1], u(s4, 16, 19)) != (0, 6, 20):
        errs.append("size interval is not < 20 um")
    if (s4[36 - 1], s4[38 - 1], s4[42 - 1], u(s4, 43, 46), s4[47 - 1]) != (2, 96, 1, 0, 10):
        errs.append("not the f000 entire-atmosphere GEFS-Aerosols product")
    if u(s5, 10, 11) != 3 or u(s5, 6, 9) != NPTS:
        errs.append("DRS is not 5.3 over all points")
    if u(s5, 16, 17) != 13 or u(s5, 18, 19) != 8:
        errs.append("E/D != 13/8")
    R = struct.unpack(">f", s5[11:15])[0]
    if not (0.0 < R < 1e8):
        errs.append(f"R {R} implausible")
    if s5[21 - 1] != 0 or s5[22 - 1] != 1 or s5[23 - 1] != 0 or s5[48 - 1] != 2 or s5[49 - 1] not in (2, 3):
        errs.append("field type / splitting / missing mgmt / differencing order / extra octets differ")
    if not 1 <= s5[20 - 1] <= 16:
        errs.append("group reference bits outside 1..16")
    if s6[6 - 1] != 255:
        errs.append("bitmap present")
    if errs:
        raise ValueError(f"{date}: " + "; ".join(errs))
    return {"nbits": s5[20 - 1], "ngroups": u(s5, 32, 35), "R": R, "extra": s5[49 - 1]}


def selftest() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gefs_aod_grib2 as enc  # test-vector encoder only

    rng = random.Random(7)
    for trial in range(12):
        n = rng.choice([5, 300, 4097])
        x, v = [], rng.randint(0, 2000)
        for _ in range(n):
            v = max(0, min(65535, v + rng.randint(-60, 60) + (rng.randint(0, 9000) if rng.random() < 0.01 else 0)))
            x.append(v)
        order = 2 if trial % 4 else 1
        nbx = rng.choice([2, 3, 4])
        try:
            p, s7 = enc.encode_drs53(x, order, nbx, rng.randint(1, 5), rng.choice([1, 2]), rng)
        except OverflowError:
            nbx = 4
            p, s7 = enc.encode_drs53(x, order, nbx, rng.randint(1, 5), rng.choice([1, 2]), rng)
        s5 = bytearray(49)
        s5[19] = p["nbits"]
        s5[31:35] = p["ngroups"].to_bytes(4, "big")
        s5[35], s5[36] = p["width_ref"], p["width_bits"]
        s5[37:41] = p["len_ref"].to_bytes(4, "big")
        s5[41] = p["len_incr"]
        s5[42:46] = p["last_len"].to_bytes(4, "big")
        s5[46], s5[47], s5[48] = p["len_bits"], order, nbx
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

    plan = []
    for line in plan_path.read_text().splitlines()[1:]:
        if line.strip():
            d, msgno, off, ln, sha = line.split("\t")
            plan.append((d, int(off), int(ln), sha))
    if len(plan) != EXPECTED_DAYS:
        fail(f"plan has {len(plan)} days")
    dates = [p[0] for p in plan]
    if dates != sorted(set(dates)):
        fail("plan dates not unique and sorted")
    t0 = _date(int(STRIDE_START[:4]), int(STRIDE_START[4:6]), int(STRIDE_START[6:]))
    for d in dates:
        dd = _date(int(d[:4]), int(d[4:6]), int(d[6:]))
        if (dd - t0).days % STRIDE_DAYS or not ("20210101" <= d <= "20251231"):
            fail(f"plan date {d} is not on the 5-day stride from 2021-01-01 within 2021-2025")
    years = {d[:4] for d in dates}
    if years != {"2021", "2022", "2023", "2024", "2025"}:
        fail(f"plan years {sorted(years)} do not span 2021-2025")
    year_counts = {}
    for d in dates:
        year_counts[int(d[:4])] = year_counts.get(int(d[:4]), 0) + 1
    expected_years = {2021: 29, 2022: 27, 2023: 21, 2024: 26, 2025: 25}
    if year_counts != expected_years:
        fail(f"plan per-year counts {year_counts} != documented {expected_years}")

    # candidates_all.tsv: full 366-date stride, kept set == plan, kept rows all E=13/D=8
    cand_path = plan_path.parent / "candidates_all.tsv"
    cand_lines = [l for l in cand_path.read_text().splitlines() if l.strip()]
    if cand_lines[0].split("\t") != ["date", "message_number", "E", "D", "nbits", "extra_octets", "kept"]:
        fail("candidates_all.tsv header changed")
    cand = [l.split("\t") for l in cand_lines[1:]]
    if len(cand) != 366:
        fail(f"candidates_all.tsv has {len(cand)} rows, expected 366")
    stride = []
    t_end = _date(2025, 12, 31)
    k = 0
    while t0 + timedelta(days=k * STRIDE_DAYS) <= t_end:
        stride.append((t0 + timedelta(days=k * STRIDE_DAYS)).strftime("%Y%m%d"))
        k += 1
    if [c[0] for c in cand] != stride:
        fail("candidates_all.tsv dates are not exactly the 5-day stride 2021-01-01..2025-12-31")
    kept = [c for c in cand if c[6] == "yes"]
    if any(c[6] not in ("yes", "no") for c in cand):
        fail("candidates_all.tsv has a kept value other than yes/no")
    if [c[0] for c in kept] != dates:
        fail("kept dates in candidates_all.tsv differ from plan dates")
    if any(c[2] != "13" or c[3] != "8" for c in kept):
        fail("a kept candidate row is not E=13, D=8")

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
    if sorted(by_date) != dates or len(rows) != EXPECTED_DAYS:
        fail(f"index has {len(rows)} rows / dates differ from plan")

    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.stem for p in out_dir.glob("*.bin"))
    if on_disk != dates:
        fail("sample files on disk differ from plan dates")

    total_bytes = 0
    digests = set()
    nbits_seen = set()
    zero_fracs = []
    tops = []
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
        if lo < 0 or hi > 65535:
            fail(f"{d}: values outside uint16 ({lo}..{hi})")
            continue
        expect = struct.pack(f"<{NPTS}H", *vals)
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
        zero_fracs.append(zf)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * NPTS,
            "value_count": NPTS, "min": lo, "max": hi, "distinct_codes": len(counts),
            "source_byte_offset": off, "source_byte_length": ln, "source_message_sha256": got_sha,
            "grib_group_reference_bits": info["nbits"], "grib_reference_value_R": info["R"],
            "grib_binary_scale_E": 13, "grib_decimal_scale_D": 8,
            "grib_extra_descriptor_octets": info["extra"],
            "sample_sha256": hashlib.sha256(expect).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{d}.bin",
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{d}: index {k}={r.get(k)!r} expected {v!r}")
        if hi <= lo or len(counts) < 100:
            fail(f"{d}: degenerate field ({len(counts)} distinct codes)")
        if hi < 4096:
            fail(f"{d}: max code {hi} too small for a 13-16 bit AOD field")
        tops.append(top)
        if top >= 0.80:
            fail(f"{d}: a single code covers {top:.3f} of the field")
        dg = hashlib.sha256(expect).digest()
        if dg in digests:
            fail(f"{d}: duplicate sample")
        digests.add(dg)
        total_bytes += len(sample)
        print(f"ok {d} nbits={info['nbits']} max={hi} distinct={len(counts)} top={top:.4f} zero={zf:.4f}", flush=True)

    if ser.get("sample_count") != len(rows) or ser.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/{ser.get('total_size_bytes')} "
             f"!= realized {len(rows)}/{total_bytes}")
    if (ser.get("numeric_kind"), ser.get("bit_width"), ser.get("endianness")) != ("uint", 16, "little"):
        fail("manifest numeric type mismatch")
    if zero_fracs:
        print(f"zero fraction range {min(zero_fracs):.4f}..{max(zero_fracs):.4f}; top-code fraction max "
              f"{max(tops):.4f}; nbits values {sorted(nbits_seen)}")
    if failures:
        print(f"verify FAILED with {len(failures)} problem(s)")
        return 1
    print(f"verify ok: {len(rows)} samples, {total_bytes} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
