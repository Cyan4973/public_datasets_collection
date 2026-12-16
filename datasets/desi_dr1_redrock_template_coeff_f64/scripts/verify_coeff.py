#!/usr/bin/env python3
"""Independent verifier for desi_dr1_redrock_template_coeff_f64.

Re-derives every sample from the downloaded redrock FITS files with its own
header reader (fixed 80-byte cards, independent TFORM table) and array-based
byte swapping, then byte-compares against the built sample, re-checks the
published SHA-256 of each source file, the index fields, stored-value min/max,
the per-row zero padding implied by NCOEFF, degenerate-row limits, the overall
exact-zero share and single-value fill, and the manifest totals.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import sys
import tomllib
from array import array
from pathlib import Path

WIDTHS = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16}
SLOTS = 10
EXPECT_NCOEFF = {b"GALAXY": 10, b"QSO": 4, b"STAR": 5}
EXPECT_SUBTYPE_NCOEFF = {(b"STAR", b"CV"): 3}  # cataclysmic-variable star template: 3 basis vectors


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def header_at(buf: bytes, pos: int) -> tuple[dict, int]:
    kv: dict[str, str] = {}
    while True:
        blk = buf[pos:pos + 2880]
        if len(blk) != 2880:
            fail("truncated FITS header")
        pos += 2880
        for k in range(36):
            c = blk[80 * k:80 * k + 80].decode("ascii")
            if c.startswith("END     ") or c.rstrip() == "END":
                return kv, pos
            if c[8:10] == "= ":
                v = c[10:]
                if v.lstrip().startswith("'"):
                    v = v.lstrip()[1:]
                    v = v[:v.index("'")].strip()
                else:
                    v = v.split("/")[0].strip()
                kv[c[:8].strip()] = v


def coeff_from_file(buf: bytes, healpix: int) -> tuple[bytes, list[int], list[bytes], list[bytes]]:
    prim, p = header_at(buf, 0)
    if prim.get("HPXPIXEL") != str(healpix):
        fail(f"healpix {healpix}: HPXPIXEL {prim.get('HPXPIXEL')}")
    h, d0 = header_at(buf, p)
    if h.get("XTENSION") != "BINTABLE" or h.get("EXTNAME") != "REDSHIFTS":
        fail(f"healpix {healpix}: HDU1 is not the REDSHIFTS BINTABLE")
    n1, n2 = int(h["NAXIS1"]), int(h["NAXIS2"])
    off = {}
    o = 0
    for i in range(1, int(h["TFIELDS"]) + 1):
        form = h[f"TFORM{i}"]
        digits = "".join(ch for ch in form if ch.isdigit())
        code = form[len(digits)]
        off[h[f"TTYPE{i}"]] = (o, form)
        o += (int(digits) if digits else 1) * WIDTHS[code]
    if o != n1:
        fail(f"healpix {healpix}: row width {o} != NAXIS1 {n1}")
    co, cform = off["COEFF"]
    if cform != "10D":
        fail(f"healpix {healpix}: COEFF form {cform}")
    no, _ = off["NCOEFF"]
    so, sform = off["SPECTYPE"]
    sw = int(sform[:-1])
    uo, uform = off["SUBTYPE"]
    uw = int(uform[:-1])
    if d0 + n1 * n2 > len(buf):
        fail(f"healpix {healpix}: REDSHIFTS truncated")
    vals = array("d")
    ncoeff = []
    spectype = []
    subtype = []
    for r in range(n2):
        b = d0 + r * n1
        vals.frombytes(buf[b + co:b + co + 80])
        ncoeff.append(int.from_bytes(buf[b + no:b + no + 8], "big", signed=True))
        spectype.append(buf[b + so:b + so + sw].rstrip(b" \0"))
        subtype.append(buf[b + uo:b + uo + uw].rstrip(b" \0"))
    if sys.byteorder == "little":
        vals.byteswap()  # FITS big-endian -> host little-endian
    else:
        fail("verifier assumes a little-endian host")
    return vals.tobytes(), ncoeff, spectype, subtype


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe)
    root = Path(a.data_root)
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    did = man["dataset_id"]
    series = [s for s in man["series"] if s.get("role") == "primary"]
    if len(series) != 1:
        fail("expected exactly one primary series")
    ser = series[0]
    pins = [ln.split("\t") for ln in (recipe / "pinned_healpix.tsv").read_text().splitlines()[1:] if ln.strip()]
    idx_path = root / "index" / did / "samples.jsonl"
    rows = [json.loads(ln) for ln in idx_path.read_text().splitlines() if ln.strip()]
    if len(rows) != len(pins):
        fail(f"index has {len(rows)} rows, pins {len(pins)}")
    dl = root / "downloads" / did
    out_dir = root / ser["output_path"]
    listed = set()
    total_bytes = total_values = total_zero = total_rows = all_zero_rows = 0
    fill = collections.Counter()
    subtype_nc = collections.Counter()
    counts = []
    for (hp_s, grp_s), row in zip(pins, rows):
        hp = int(hp_s)
        name = f"redrock-main-dark-{hp}.coeff.f64le.bin"
        exp_path = f"samples/{did}/{ser['id']}/{name}"
        want = {"dataset_id": did, "series_id": ser["id"], "sample_path": exp_path, "numeric_kind": "float",
                "bit_width": 64, "endianness": "little", "element_size_bytes": 8, "float_format": "ieee754",
                "healpix": hp}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"index {hp}: {k}={row.get(k)!r} expected {v!r}")
        src = dl / grp_s / f"redrock-main-dark-{hp}.fits"
        buf = src.read_bytes()
        sums = (dl / grp_s / f"redux_iron_healpix_main_dark_{grp_s}_{hp}.sha256sum").read_text().split()
        pub = sums[sums.index(src.name) - 1] if src.name in sums else None
        if hashlib.sha256(buf).hexdigest() != pub:
            fail(f"healpix {hp}: source sha256 does not match published digest")
        ref, ncoeff, spectype, subtype = coeff_from_file(buf, hp)
        got = (root / exp_path).read_bytes()
        if got != ref:
            fail(f"healpix {hp}: sample bytes differ from independent decode")
        listed.add(name)
        stored = array("d", got)
        n = len(stored)
        if n != row["value_count"] or len(got) != row["sample_size_bytes"] or n != SLOTS * len(ncoeff):
            fail(f"healpix {hp}: value_count/sample_size_bytes mismatch")
        if any(not math.isfinite(v) for v in stored):
            fail(f"healpix {hp}: non-finite value")
        if min(stored) != row["min"] or max(stored) != row["max"]:
            fail(f"healpix {hp}: index min/max not equal to stored values")
        if min(stored) == max(stored):
            fail(f"healpix {hp}: constant sample")
        zr = 0
        cls = collections.Counter()
        for r, (nc, st, sub) in enumerate(zip(ncoeff, spectype, subtype)):
            want_nc = EXPECT_SUBTYPE_NCOEFF.get((st, sub), EXPECT_NCOEFF.get(st))
            if want_nc != nc:
                fail(f"healpix {hp} row {r}: SPECTYPE {st!r} SUBTYPE {sub!r} with NCOEFF {nc}")
            subtype_nc[f"{st.decode()}/{sub.decode()}:{nc}"] += 1
            rec = stored[SLOTS * r:SLOTS * r + SLOTS]
            if any(v != 0.0 for v in rec[nc:]):
                fail(f"healpix {hp} row {r}: nonzero COEFF beyond NCOEFF")
            if all(v == 0.0 for v in rec):
                zr += 1
            cls[st.decode()] += 1
        if zr != row["all_zero_rows"] or zr * 2 > len(ncoeff):
            fail(f"healpix {hp}: all-zero rows {zr} (index {row['all_zero_rows']}, limit 50%)")
        if dict(cls) != row["class_rows"]:
            fail(f"healpix {hp}: class counts differ from index")
        z = sum(1 for v in stored if v == 0.0)
        if z != row["zero_values"]:
            fail(f"healpix {hp}: zero count differs from index")
        nonzero = {v for v in stored if v != 0.0}
        if len(nonzero) < min(10, n - z):
            fail(f"healpix {hp}: too few distinct nonzero values")
        fill.update(got[i:i + 8] for i in range(0, len(got), 8))
        total_bytes += len(got)
        total_values += n
        total_zero += z
        total_rows += len(ncoeff)
        all_zero_rows += zr
        counts.append(n)
    extra = {p.name for p in out_dir.iterdir()} - listed
    if extra:
        fail(f"unexpected files in {out_dir}: {sorted(extra)[:5]}")
    if total_values < 10_000:
        fail("below 10,000-value floor")
    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if median < 1000:
        fail(f"median sample {median} values < 1000")
    zero_share = total_zero / total_values
    top_share = fill.most_common(1)[0][1] / total_values
    if zero_share >= 0.5 or top_share >= 0.8:
        fail(f"zero share {zero_share:.4f} / top-value share {top_share:.4f} too high")
    if all_zero_rows * 10 > total_rows:
        fail(f"all-zero COEFF rows {all_zero_rows} exceed 10% of {total_rows}")
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(json.dumps({"verify": "ok", "samples": len(rows), "values": total_values, "bytes": total_bytes,
                      "median_values": median, "min_values": counts[0], "max_values": counts[-1],
                      "rows": total_rows, "all_zero_rows": all_zero_rows,
                      "zero_share": round(zero_share, 6), "top_value_share": round(top_share, 6),
                      "subtype_ncoeff_rows": dict(sorted(subtype_nc.items()))}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
