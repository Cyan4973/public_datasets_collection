#!/usr/bin/env python3
"""Independent verifier for noaa_nam_conusnest_refc_composite_reflectivity_codes_u16.

usage: verify_refc.py <data_root> <manifest.toml> <plan.tsv>

Re-derives every sample from the downloaded GRIB2 message with its own section
walker (WMO 1-based octet numbers), its own bitmap reader (per-byte popcount table,
masked-point list compared with the documented 76-point corner wedge) and a
per-value streaming bit reader (the build decoder unpacks whole groups through big
integers and integrates order-2 differences in one pass; this one reads value by
value and integrates in two cumulative passes). Requires byte equality with the
built sample and checks index fields, scope, value domain and non-degeneracy.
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

DATASET_ID = "noaa_nam_conusnest_refc_composite_reflectivity_codes_u16"
SERIES_ID = "refc_codes_u16"
NX, NY = 1799, 1059
NPTS = NX * NY
NDATA = 1_905_065
EXPECTED_DAYS = 125
STRIDE_START = _date(2021, 9, 16)
LAST_PREFIX = _date(2026, 11, 3)
STRIDE_DAYS = 15
# Masked (bitmap 0) points as (row from south, column from west): a corner wedge at
# the south-east edge of the 1799 x 1059 grid, outside the NAM nest's own domain.
# Row r is masked from column MASK_START[r] through 1798.
MASK_START = [1793, 1793, 1794, 1794, 1794, 1794, 1795, 1795, 1795, 1795, 1795,
              1796, 1796, 1796, 1796, 1797, 1797, 1797, 1797, 1798, 1798, 1798, 1798]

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


def decode(sec5: bytes, sec7: bytes, n: int) -> list[int]:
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
    if sum(lng) != n:
        raise ValueError(f"group lengths sum {sum(lng)} != {n}")
    raw: list[int] = []
    app = raw.append
    rd = br.read
    for r, w, ln in zip(refs, wid, lng):
        if w == 0:
            raw.extend([r] * ln)
            continue
        for _ in range(ln):
            app(r + rd(w))
    if order == 2:
        out = [first[0], first[1]]
        e = first[1] - first[0]
        x = first[1]
        for i in range(2, n):
            e += raw[i] + hmin
            x += e
            out.append(x)
    elif order == 1:
        out = [first[0]]
        x = first[0]
        for i in range(1, n):
            x += raw[i] + hmin
            out.append(x)
    else:
        raise ValueError(f"order {order}")
    return out


POPCOUNT = [bin(i).count("1") for i in range(256)]


def check_bitmap(s6: bytes) -> str:
    if int.from_bytes(s6[0:4], "big") != 6 + (NPTS + 7) // 8 or s6[6 - 1] != 0:
        raise ValueError("section 6 is not a full explicit bitmap")
    bm = s6[6:]
    present = sum(POPCOUNT[b] for b in bm)
    if present != NDATA:
        raise ValueError(f"bitmap has {present} present points, expected {NDATA}")
    masked = []
    for bi, b in enumerate(bm):
        if b != 0xFF:
            for j in range(8):
                k = bi * 8 + j
                if not (b >> (7 - j)) & 1:
                    masked.append(k)
    want = [r * NX + c for r, c0 in enumerate(MASK_START) for c in range(c0, NX)]
    tail = [k for k in masked if k >= NPTS]
    if [k for k in masked if k < NPTS] != want or any(k >= (NPTS + 7) // 8 * 8 for k in tail):
        raise ValueError("masked points differ from the documented south-east corner wedge")
    if present + len(want) != NPTS:
        raise ValueError("bitmap padding bits set")
    return hashlib.sha256(bm).hexdigest()


def check_layout(secs: dict[int, bytes], date: str) -> dict:
    s1, s3, s4, s5 = secs[1], secs[3], secs[4], secs[5]
    u = lambda s, a, b: int.from_bytes(s[a - 1:b], "big")  # noqa: E731
    errs = []
    if u(s1, 6, 7) != 7 or s1[12 - 1] != 1:
        errs.append("centre/reference significance")
    if f"{u(s1, 13, 14):04d}{s1[14]:02d}{s1[15]:02d}{s1[16]:02d}{s1[17]:02d}{s1[18]:02d}" != date + "000000":
        errs.append("reference time != date 00Z")
    if len(s3) != 81 or u(s3, 13, 14) != 30 or u(s3, 7, 10) != NPTS or (u(s3, 31, 34), u(s3, 35, 38)) != (NX, NY):
        errs.append("grid is not template 3.30 1799x1059")
    # La1, Lo1, LaD, LoV, Dx, Dy (mm), scan mode, Latin1, Latin2
    if (u(s3, 39, 42), u(s3, 43, 46), u(s3, 48, 51), u(s3, 52, 55)) != (21138000, 237280000, 38500000, 262500000):
        errs.append("grid anchor/orientation differ")
    if (u(s3, 56, 59), u(s3, 60, 63), s3[65 - 1], u(s3, 66, 69), u(s3, 70, 73)) != (3000000, 3000000, 0x40, 38500000, 38500000):
        errs.append("grid spacing/scan mode/tangent latitudes differ")
    if len(s4) != 34 or u(s4, 8, 9) != 0 or (s4[10 - 1], s4[11 - 1]) != (16, 196):
        errs.append("product is not 4.0 category 16 parameter 196 (REFC)")
    if (s4[12 - 1], s4[14 - 1], s4[18 - 1], u(s4, 19, 22), s4[23 - 1], s4[29 - 1]) != (2, 84, 1, 1, 200, 255):
        errs.append("not the NAM f01 entire-atmosphere product")
    if u(s5, 10, 11) != 3 or u(s5, 6, 9) != NDATA:
        errs.append("DRS is not 5.3 over 1,905,065 points")
    if struct.unpack(">f", s5[11:15])[0] != -2000.0 or u(s5, 16, 17) != 0 or u(s5, 18, 19) != 2:
        errs.append("R/E/D != -2000/0/2")
    if s5[20 - 1] != 15:
        errs.append("group reference bits != 15")
    if s5[21 - 1] != 0 or s5[22 - 1] != 1 or s5[23 - 1] != 0 or s5[48 - 1] != 2 or s5[49 - 1] != 2:
        errs.append("field type / splitting / missing mgmt / differencing order / extra octets differ")
    if errs:
        raise ValueError(f"{date}: " + "; ".join(errs))
    return {"nbits": s5[20 - 1], "ngroups": u(s5, 32, 35)}


def selftest() -> None:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import nam_refc_grib2 as enc  # test-vector encoder only

    rng = random.Random(11)
    for trial in range(12):
        n = rng.choice([5, 300, 4097])
        x, v = [], 0
        for _ in range(n):
            if rng.random() < 0.05:
                v = 0 if v else rng.randint(500, 6000)
            elif v:
                v = max(1, min(9500, v + rng.randint(-120, 120)))
            x.append(v)
        order = 2 if trial % 4 else 1
        nbx = rng.choice([2, 3, 4])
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
    # synthetic bitmap with exactly the documented wedge masked
    bm = bytearray(b"\xff" * ((NPTS + 7) // 8))
    for r, c0 in enumerate(MASK_START):
        for c in range(c0, NX):
            k = r * NX + c
            bm[k // 8] &= ~(1 << (7 - k % 8)) & 0xFF
    for k in range(NPTS, len(bm) * 8):
        bm[k // 8] &= ~(1 << (7 - k % 8)) & 0xFF
    check_bitmap(struct.pack(">IBB", 6 + len(bm), 6, 0) + bytes(bm))
    print("verify selftest ok: 12 synthetic template-5.3 round trips, synthetic wedge bitmap")


def stride_dates() -> list[str]:
    out, k = [], 0
    while STRIDE_START + timedelta(days=k * STRIDE_DAYS) <= LAST_PREFIX:
        out.append((STRIDE_START + timedelta(days=k * STRIDE_DAYS)).strftime("%Y%m%d"))
        k += 1
    return out


def main() -> int:
    data_root, manifest_path, plan_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    selftest()
    if len(MASK_START) != 23 or sum(NX - c for c in MASK_START) != NPTS - NDATA:
        fail("documented mask wedge does not total 76 points")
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
    if len(plan) != EXPECTED_DAYS:
        fail(f"plan has {len(plan)} days, expected {EXPECTED_DAYS}")
    if dates != sorted(set(dates)):
        fail("plan dates not unique and sorted")
    stride = stride_dates()
    if not set(dates) <= set(stride):
        fail("plan has dates off the 15-day stride from 2021-09-16")
    years = sorted({d[:4] for d in dates})
    if years != ["2021", "2022", "2023", "2024", "2025", "2026"]:
        fail(f"plan years {years} do not span 2021-2026")
    months = {d[4:6] for d in dates}
    if len(months) != 12:
        fail(f"plan covers only {len(months)} calendar months")

    cand_lines = [l for l in (plan_path.parent / "candidates_all.tsv").read_text().splitlines() if l.strip()]
    if cand_lines[0].split("\t") != ["date", "status", "offset", "length", "note"]:
        fail("candidates_all.tsv header changed")
    cand = [l.split("\t") for l in cand_lines[1:]]
    if [c[0] for c in cand] != stride:
        fail("candidates_all.tsv dates are not exactly the 15-day stride 2021-09-16..2026-11-03")
    if [c[0] for c in cand if c[1] == "keep"] != dates:
        fail("kept candidates differ from plan dates")
    if any((c[0], int(c[2]), int(c[3])) != (p[0], p[1], p[2]) for c, p in zip([c for c in cand if c[1] == "keep"], plan)):
        fail("candidate offsets/lengths differ from plan")

    dl = data_root / "downloads" / DATASET_ID
    msgs = {}
    for line in (dl / "messages.tsv").read_text().splitlines()[1:]:
        d, off, ln, sha, url = line.split("\t")
        msgs[d] = (int(off), int(ln), sha, url)

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    by_date = {Path(r["sample_path"]).stem: r for r in rows}
    if sorted(by_date) != dates or len(rows) != len(dates):
        fail(f"index has {len(rows)} rows / dates differ from plan")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if sorted(p.stem for p in out_dir.glob("*.bin")) != dates:
        fail("sample files on disk differ from plan dates")

    total_bytes = 0
    digests: dict[bytes, str] = {}
    bitmaps = set()
    floors = []
    prev_vals = None
    for d, off, ln, sha in plan:
        buf = (dl / "grib" / f"{d}.grib2").read_bytes()
        got_sha = hashlib.sha256(buf).hexdigest()
        if len(buf) != ln or (sha != "-" and got_sha != sha) or msgs.get(d, (0, 0, ""))[2] != got_sha:
            fail(f"{d}: source message size/sha mismatch")
            continue
        try:
            secs = walk(buf)
            info = check_layout(secs, d)
            bitmaps.add(check_bitmap(secs[6]))
            vals = decode(secs[5], secs[7], NDATA)
        except ValueError as exc:
            fail(f"{d}: {exc}")
            continue
        lo, hi = min(vals), max(vals)
        if lo < 0 or hi > 65535:
            fail(f"{d}: values outside uint16 ({lo}..{hi})")
            continue
        expect = struct.pack(f"<{NDATA}H", *vals)
        r = by_date.get(d)
        if r is None:
            continue
        sample = (data_root / r["sample_path"]).read_bytes()
        if sample != expect:
            fail(f"{d}: built sample differs from independent decode")
        counts: dict[int, int] = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        floor = counts.get(0, 0) / NDATA
        top = max(counts.values()) / NDATA
        floors.append((floor, d))
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * NDATA,
            "value_count": NDATA, "min": lo, "max": hi, "distinct_codes": len(counts),
            "source_byte_offset": off, "source_byte_length": ln, "source_message_sha256": got_sha,
            "grib_group_reference_bits": info["nbits"], "grib_number_of_groups": info["ngroups"],
            "grib_reference_value_R": -2000.0, "grib_binary_scale_E": 0, "grib_decimal_scale_D": 2,
            "floor_fraction": round(floor, 6), "top_code_fraction": round(top, 6),
            "sample_sha256": hashlib.sha256(expect).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{d}.bin",
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{d}: index {k}={r.get(k)!r} expected {v!r}")
        # degeneracy: constant, too few codes, no precipitation-strength echo, near-empty
        if hi <= lo or len(counts) < 1000:
            fail(f"{d}: degenerate field ({len(counts)} distinct codes)")
        if hi < 4000:
            fail(f"{d}: max code {hi} (< 20 dBZ): no precipitation echo anywhere")
        if floor >= 0.99:
            fail(f"{d}: floor code covers {floor:.4f} of the field")
        if counts.get(0, 0) != max(counts.values()):
            fail(f"{d}: the -20 dBZ floor (code 0) is not the dominant code")
        dg = hashlib.sha256(expect).digest()
        if dg in digests:
            fail(f"{d}: duplicate of {digests[dg]}")
        digests[dg] = d
        if prev_vals is not None:
            same = sum(1 for a, b in zip(prev_vals, vals) if a == b and a)
            nz = sum(1 for a in vals if a)
            if nz and same / nz > 0.5:
                fail(f"{d}: more than half of the echo points identical to the previous sample")
        prev_vals = vals
        total_bytes += len(sample)
        print(f"ok {d} groups={info['ngroups']} max={hi} distinct={len(counts)} floor={floor:.4f}", flush=True)

    if len(bitmaps) > 1:
        fail(f"{len(bitmaps)} different bitmaps across samples")
    if ser.get("sample_count") != len(rows) or ser.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/{ser.get('total_size_bytes')} "
             f"!= realized {len(rows)}/{total_bytes}")
    if (ser.get("numeric_kind"), ser.get("bit_width"), ser.get("endianness")) != ("uint", 16, "little"):
        fail("manifest numeric type mismatch")
    if floors:
        fs = sorted(floors)
        over = [d for f, d in fs if f >= 0.80]
        print(f"floor (code 0 = -20 dBZ) share min/median/max {fs[0][0]:.4f}/{fs[len(fs) // 2][0]:.4f}/{fs[-1][0]:.4f}; "
              f"pooled {sum(f for f, _ in fs) / len(fs):.4f}; {len(over)} sample(s) >= 0.80: {' '.join(over)}")
    if failures:
        print(f"verify FAILED with {len(failures)} problem(s)")
        return 1
    print(f"verify ok: {len(rows)} samples, {total_bytes} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
