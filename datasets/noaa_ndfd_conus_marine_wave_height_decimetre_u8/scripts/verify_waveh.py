#!/usr/bin/env python3
"""Independent verifier for noaa_ndfd_conus_marine_wave_height_decimetre_u8.

usage: verify_waveh.py <data_root> <manifest.toml> <sources.tsv>

Re-derives every sample from the downloaded bulletin with its own WMO framing
parser, section walker (octet-number based) and a value-by-value streaming bit
reader that applies the primary missing-value rule per value and integrates
spatial differences in two cumulative passes over the non-missing values (the build
decoder unpacks whole groups through big integers and integrates in one pass).
Requires byte equality with the built sample and checks index fields, manifest
totals, scope, value domain and non-degeneracy, with the same missing policy as the
build (missing -> 255; any valid code >= 255 is fatal).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "noaa_ndfd_conus_marine_wave_height_decimetre_u8"
SERIES_ID = "wave_height_dm_u8"
NX, NY = 2145, 1377
NPTS = NX * NY
EXPECTED = 115
GRID_START = dt.date(2024, 6, 1)
MISSING = 255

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


def split_wmo(buf: bytes) -> tuple[bytes, bytes]:
    """Return (outer TTAAii, bulletin TTAAii) and the GRIB message."""
    if buf[0:4] != b"****" or buf[14:19] != b"****\n":
        raise ValueError("outer length marker missing")
    outer = buf[19:40]
    if not (outer.startswith(b"YKUZ98 KWBN ") and outer.endswith(b"\r\r\n")):
        raise ValueError(f"outer heading {outer!r}")
    if buf[40:44] != b"****" or buf[54:59] != b"****\n":
        raise ValueError("bulletin length marker missing")
    blen = int(buf[44:54])
    inner = buf[59:80]
    if not (inner.startswith(b"YKUB01 KWBN ") and inner.endswith(b"\r\r\n")):
        raise ValueError(f"bulletin heading {inner!r}")
    grib = buf[80:]
    if blen != len(grib) + 21:
        raise ValueError(f"bulletin length {blen} != {len(grib)} + 21")
    return outer + inner, grib


def walk(buf: bytes) -> dict[int, bytes]:
    if buf[:4] != b"GRIB" or buf[-4:] != b"7777":
        raise ValueError("bad GRIB framing")
    if int.from_bytes(buf[8:16], "big") != len(buf) or buf[7] != 2 or buf[6] != 10:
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


def check_layout(secs: dict[int, bytes], date: str) -> dict:
    s1, s3, s4, s5, s6 = secs[1], secs[3], secs[4], secs[5], secs[6]
    u = lambda s, a, b: int.from_bytes(s[a - 1:b], "big")  # noqa: E731
    errs = []
    if (u(s1, 6, 7), u(s1, 8, 9)) != (8, 65535):
        errs.append("centre != 8/65535")
    if f"{u(s1, 13, 14):04d}{s1[14]:02d}{s1[15]:02d}" != date:
        errs.append("reference date differs")
    if u(s3, 13, 14) != 30 or u(s3, 7, 10) != NPTS or (u(s3, 31, 34), u(s3, 35, 38)) != (NX, NY):
        errs.append("grid is not template 3.30 2145x1377")
    if (u(s3, 39, 42), u(s3, 43, 46), u(s3, 56, 59), u(s3, 60, 63), s3[65 - 1]) != \
            (20191999, 238445999, 2539703, 2539703, 0x50):
        errs.append("grid origin/spacing/scan mode differ")
    if (u(s3, 48, 51), u(s3, 52, 55), u(s3, 66, 69), u(s3, 70, 73)) != (25000000, 265000000, 25000000, 25000000):
        errs.append("projection parameters differ")
    if (u(s4, 8, 9), s4[10 - 1], s4[11 - 1], s4[12 - 1], s4[18 - 1], u(s4, 19, 22), s4[23 - 1]) != \
            (0, 0, 5, 2, 0, 30, 1):
        errs.append("product is not 4.0 waveh (10/0/5) forecast 30 min at surface")
    tmpl = u(s5, 10, 11)
    if tmpl not in (2, 3) or u(s5, 6, 9) != NPTS:
        errs.append("DRS is not 5.2/5.3 over all points")
    if struct.unpack(">f", s5[11:15])[0] != 0.0 or u(s5, 16, 17) != 0 or u(s5, 18, 19) != 1:
        errs.append("R/E/D != 0/0/1")
    if s5[22 - 1] != 1 or s5[23 - 1] != 1 or struct.unpack(">f", s5[23:27])[0] != 9999.0:
        errs.append("group splitting / missing management / substitute differ")
    if s6[6 - 1] != 255:
        errs.append("bitmap present")
    if errs:
        raise ValueError(f"{date}: " + "; ".join(errs))
    return {"template": tmpl, "nbits": s5[20 - 1], "ngroups": u(s5, 32, 35)}


def decode(sec5: bytes, sec7: bytes, npts: int) -> bytes:
    """Template 5.2/5.3 decode with primary missing values (octets per WMO table)."""
    g = lambda a, b: int.from_bytes(sec5[a - 1:b], "big")  # noqa: E731
    tmpl = g(10, 11)
    nbits = sec5[20 - 1]
    ng = g(32, 35)
    wref, wbits = sec5[36 - 1], sec5[37 - 1]
    lref, linc, last, lbits = g(38, 41), sec5[42 - 1], g(43, 46), sec5[47 - 1]
    order = nbx = 0
    if tmpl == 3:
        order, nbx = sec5[48 - 1], sec5[49 - 1]
    br = Bits(sec7, 5)
    first = [signmag(br.read(8 * nbx), 8 * nbx) for _ in range(order)]
    hmin = signmag(br.read(8 * nbx), 8 * nbx) if order else 0
    refs = [br.read(nbits) for _ in range(ng)]
    br.align()
    wid = [wref + br.read(wbits) for _ in range(ng)]
    br.align()
    lng = [lref + linc * br.read(lbits) for _ in range(ng)]
    br.align()
    lng[-1] = last
    if sum(lng) != npts:
        raise ValueError(f"group lengths sum {sum(lng)} != {npts}")
    allmiss = (1 << nbits) - 1
    mask: list[bool] = []      # True = missing
    raw: list[int] = []        # non-missing (reference + packed) values in order
    for r, w, ln in zip(refs, wid, lng):
        if w == 0:
            if r == allmiss:
                mask.extend([True] * ln)
            else:
                mask.extend([False] * ln)
                raw.extend([r] * ln)
            continue
        ones = (1 << w) - 1
        for _ in range(ln):
            v = br.read(w)
            if v == ones:
                mask.append(True)
            else:
                mask.append(False)
                raw.append(r + v)
    if order == 2:
        vals = [first[0], first[1]]
        e = first[1] - first[0]
        x = first[1]
        for i in range(2, len(raw)):
            e += raw[i] + hmin
            x += e
            vals.append(x)
    elif order == 1:
        vals = [first[0]]
        x = first[0]
        for i in range(1, len(raw)):
            x += raw[i] + hmin
            vals.append(x)
    else:
        vals = raw
    if vals and (min(vals) < 0 or max(vals) >= MISSING):
        raise ValueError(f"valid codes outside 0..254: {min(vals)}..{max(vals)}")
    out = bytearray([MISSING]) * npts
    j = 0
    for i, m in enumerate(mask):
        if not m:
            out[i] = vals[j]
            j += 1
    if j != len(vals):
        raise ValueError("mask/value count mismatch")
    return bytes(out)


def selftest() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import ndfd_grib2  # test-vector encoder only

    rng = random.Random(11)
    for trial in range(16):
        n = rng.choice([7, 300, 4097])
        x = ndfd_grib2.synthetic_field(rng, n, trial % 4)
        tmpl = 2 if trial % 3 == 0 else 3
        order = 2 if trial % 2 else 1
        p, s7 = ndfd_grib2.encode_drs5x(x, tmpl, order, 4, rng.randint(1, 5), rng.choice([1, 2]), rng)
        s5 = bytearray(49 if tmpl == 3 else 47)
        s5[9:11] = tmpl.to_bytes(2, "big")
        s5[19] = p["nbits"]
        s5[31:35] = p["ngroups"].to_bytes(4, "big")
        s5[35], s5[36] = p["width_ref"], p["width_bits"]
        s5[37:41] = p["len_ref"].to_bytes(4, "big")
        s5[41] = p["len_incr"]
        s5[42:46] = p["last_len"].to_bytes(4, "big")
        s5[46] = p["len_bits"]
        if tmpl == 3:
            s5[47], s5[48] = order, 4
        want = bytes(MISSING if v is None else v for v in x)
        if decode(bytes(s5), s7, n) != want:
            raise SystemExit(f"verify selftest failed (trial {trial})")
    print("verify selftest ok: 16 synthetic template-5.2/5.3 round trips with missing values")


def main() -> int:
    data_root, manifest_path, sources_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    selftest()
    manifest = tomllib.loads(manifest_path.read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ser = series[0]

    sources = []
    for line in sources_path.read_text().splitlines()[1:]:
        if line.strip():
            d, key, plen, sha = line.split("\t")
            sources.append((d, key, int(plen), sha))
    dates = [s[0] for s in sources]
    if len(sources) != EXPECTED or len(set(dates)) != EXPECTED or dates != sorted(dates):
        fail(f"sources has {len(sources)} rows / not unique and sorted")
    for k, d in enumerate(dates):
        grid = GRID_START + dt.timedelta(days=8 * k)
        got = dt.date(int(d[:4]), int(d[4:6]), int(d[6:]))
        if not 0 <= (got - grid).days <= 2:
            fail(f"source date {d} is not within 2 days after grid day {grid}")

    dl = data_root / "downloads" / DATASET_ID
    fetched = {}
    for line in (dl / "bulletins.tsv").read_text().splitlines()[1:]:
        d, key, plen, sha, url = line.split("\t")
        fetched[d] = (key, int(plen), sha)

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    by_date = {Path(r["sample_path"]).stem: r for r in rows}
    if sorted(by_date) != dates or len(rows) != EXPECTED:
        fail(f"index has {len(rows)} rows / dates differ from sources")

    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if sorted(p.stem for p in out_dir.glob("*.bin")) != dates:
        fail("sample files on disk differ from sources dates")

    total_bytes = 0
    digests = set()
    templates: dict[int, int] = {}
    miss_fracs = []
    maxima = []
    global_hist = [0] * 256
    for d, key, plen, sha in sources:
        src = dl / "bulletins" / (key.rsplit("/", 1)[1] + ".ykub01")
        try:
            buf = src.read_bytes()
        except OSError as exc:
            fail(f"{d}: {exc}")
            continue
        got_sha = hashlib.sha256(buf).hexdigest()
        if len(buf) != plen or (sha != "-" and got_sha != sha) or fetched.get(d, ("", 0, ""))[2] != got_sha:
            fail(f"{d}: source bulletin size/sha mismatch")
            continue
        try:
            _, grib = split_wmo(buf)
            secs = walk(grib)
            info = check_layout(secs, d)
            codes = decode(secs[5], secs[7], NPTS)
        except ValueError as exc:
            fail(f"{d}: {exc}")
            continue
        templates[info["template"]] = templates.get(info["template"], 0) + 1
        r = by_date.get(d)
        if r is None:
            continue
        sample = (data_root / r["sample_path"]).read_bytes()
        if sample != codes:
            fail(f"{d}: built sample differs from independent decode")
        hist = [0] * 256
        for v in codes:
            hist[v] += 1
        for i in range(256):
            global_hist[i] += hist[i]
        valid = [i for i in range(255) if hist[i]]
        mf = hist[MISSING] / NPTS
        miss_fracs.append(mf)
        maxima.append(max(valid) if valid else -1)
        checks = {
            "value_count": r.get("value_count") == NPTS,
            "sample_size_bytes": r.get("sample_size_bytes") == NPTS == len(sample),
            "dtype": (r.get("numeric_kind"), r.get("bit_width"), r.get("endianness"),
                      r.get("element_size_bytes")) == ("uint", 8, "little", 1),
            "dataset/series": (r.get("dataset_id"), r.get("series_id")) == (DATASET_ID, SERIES_ID),
            "min/max": (r.get("min"), r.get("max")) == ((min(valid), max(valid)) if valid else (None, None)),
            "missing_count": r.get("missing_count") == hist[MISSING],
            "template": r.get("grib_data_template") == f"5.{info['template']}",
            "source_sha": r.get("source_prefix_sha256") == got_sha,
            "missing_fraction<0.80": mf < 0.80,
            "distinct_valid>=3": len(valid) >= 3,
            "not_constant": len(valid) >= 2,
        }
        for name, ok in checks.items():
            if not ok:
                fail(f"{d}: check {name} failed")
        digest = hashlib.sha256(sample).hexdigest()
        if digest in digests:
            fail(f"{d}: duplicate sample")
        digests.add(digest)
        total_bytes += len(sample)

    if ser.get("sample_count") != EXPECTED:
        fail(f"manifest sample_count {ser.get('sample_count')} != {EXPECTED}")
    if ser.get("total_size_bytes") != total_bytes or total_bytes != EXPECTED * NPTS:
        fail(f"manifest total_size_bytes {ser.get('total_size_bytes')} != realized {total_bytes}")
    if (ser.get("numeric_kind"), ser.get("bit_width"), ser.get("endianness")) != ("uint", 8, "little"):
        fail("manifest dtype differs")
    nvalid = sum(global_hist[:255])
    top = sorted(((global_hist[i], i) for i in range(255)), reverse=True)[:8]
    lattice = sum(global_hist[i] for i in range(0, 255, 3)) / max(nvalid, 1)
    if miss_fracs:
        print(f"samples={len(miss_fracs)} bytes={total_bytes} templates={templates} "
              f"missing_fraction={min(miss_fracs):.4f}..{max(miss_fracs):.4f} "
              f"per-sample max code={min(maxima)}..{max(maxima)} "
              f"valid codes on 3-dm lattice={lattice:.3f} top codes={[(i, c) for c, i in top]}")
    if failures:
        print(f"verify FAILED: {len(failures)} problem(s)")
        return 1
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
