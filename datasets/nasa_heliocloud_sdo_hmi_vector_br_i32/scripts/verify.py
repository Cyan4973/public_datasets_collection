#!/usr/bin/env python3
"""Independent verification of the SDO/HMI Br int32 samples.

Does not import hmi_fits.py or build.py. It re-walks each pinned download with
its own FITS card reader, re-checks SHA-256 (download_plan.tsv), the S3 ETag
and the DATASUM (struct word sums), decodes every RICE_1 tile with a byte-wise
port of CFITSIO fits_rdecomp (32-bit: fsbits 5, fsmax 25, bbits 32), compares
each decoded row with the emitted sample, and re-applies the missing-value
policy:
  * BLANK -2147483648 is kept as stored (BSCALE 0.01 not applied);
  * every non-blank pixel lies within RSUN_OBS/0.5 + 2 px of the image centre
    (CRPIX 2048.5), i.e. the blanks are the off-disk mask; blanks inside
    RSUN - 4 px are at most 2% of that inner disk; the valid count is
    0.97..1.002 x the disk area;
then checks degeneracy, header statistics, index fields, manifest totals and
the realized scope (13 frames, one per calendar year 2011..2023).
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "nasa_heliocloud_sdo_hmi_vector_br_i32"
SERIES_ID = "hmi_br_radial_field_code_i32"
N = 4096
NPIX = N * N
BLANK = -2147483648
CENTER = 2047.5  # zero-based pixel coordinate of CRPIX 2048.5
EXPECTED_FILES = 13
YEARS = {str(y) for y in range(2011, 2024)}
PART = 8 * 1024 * 1024

NONZERO_COUNT = [0] + [b.bit_length() for b in range(1, 256)]
LEAD_BLANK = re.compile(rb"(?:\x00\x00\x00\x80)*")      # INT_MIN little-endian
TRAIL_BLANK = re.compile(rb"(?:\x80\x00\x00\x00)*")     # same, on reversed bytes


class VerifyError(Exception):
    pass


# ------------------------------------------------------------ FITS reading
def cards_at(blob: bytes, offset: int) -> tuple[dict, dict, int]:
    """Return (values, raw card text by key, data offset). First occurrence wins."""
    out: dict = {}
    raw: dict = {}
    pos = offset
    while pos + 2880 <= len(blob):
        for i in range(36):
            text = blob[pos + 80 * i:pos + 80 * (i + 1)].decode("ascii")
            key = text[:8].strip()
            if key == "END":
                return out, raw, pos + 2880
            if text[8:10] != "= " or key in out:
                continue
            raw[key] = text
            val = text[10:].strip()
            if val.startswith("'"):
                end = val.find("'", 1)
                while end != -1 and val[end + 1:end + 2] == "'":
                    end = val.find("'", end + 2)
                out[key] = val[1:end].replace("''", "'").rstrip()
            else:
                token = val.split("/")[0].strip()
                if token in ("T", "F"):
                    out[key] = token == "T"
                elif token == "":
                    out[key] = None
                else:
                    try:
                        out[key] = int(token)
                    except ValueError:
                        out[key] = float(token)
        pos += 2880
    raise VerifyError("header without END")


def word_sum(buf: bytes) -> int:
    total = 0
    step = 4 * 65536
    for i in range(0, len(buf), step):
        chunk = buf[i:i + step]
        total += sum(struct.unpack(f">{len(chunk) // 4}I", chunk))
    while total > 0xFFFFFFFF:
        total = (total & 0xFFFFFFFF) + (total >> 32)
    return total


def etag(blob: bytes, pinned: str) -> str:
    if "-" not in pinned:
        return hashlib.md5(blob).hexdigest()
    parts = [hashlib.md5(blob[i:i + PART]).digest() for i in range(0, len(blob), PART)]
    return hashlib.md5(b"".join(parts)).hexdigest() + f"-{len(parts)}"


# ------------------------------------------------------------ Rice (byte-wise, 32-bit)
def rice_decode_bytewise(c: bytes, nx: int, nblock: int = 32) -> array:
    """Line-by-line port of CFITSIO fits_rdecomp (fsbits 5, fsmax 25, bbits 32)."""
    clen = len(c)
    if clen < 5:
        raise VerifyError("tile too short")
    lastpix = (c[0] << 24) | (c[1] << 16) | (c[2] << 8) | c[3]
    ci = 4
    b = c[ci]
    ci += 1
    nbits = 8
    out = array("I", bytes(4 * nx))
    i = 0
    try:
        while i < nx:
            nbits -= 5
            while nbits < 0:
                b = (b << 8) | c[ci]
                ci += 1
                nbits += 8
            fs = (b >> nbits) - 1
            b &= (1 << nbits) - 1
            imax = i + nblock
            if imax > nx:
                imax = nx
            if fs < 0:
                while i < imax:
                    out[i] = lastpix
                    i += 1
            elif fs == 25:
                while i < imax:
                    k = 32 - nbits
                    diff = (b << k) & 0xFFFFFFFF
                    k -= 8
                    while k >= 0:
                        b = c[ci]
                        ci += 1
                        diff |= b << k
                        k -= 8
                    if nbits > 0:
                        b = c[ci]
                        ci += 1
                        diff |= b >> (-k)
                        b &= (1 << nbits) - 1
                    else:
                        b = 0
                    if diff & 1:
                        diff = ~(diff >> 1)
                    else:
                        diff >>= 1
                    lastpix = (diff + lastpix) & 0xFFFFFFFF
                    out[i] = lastpix
                    i += 1
            elif fs > 25:
                raise VerifyError(f"invalid block code fs={fs}")
            else:
                while i < imax:
                    while b == 0:
                        nbits += 8
                        b = c[ci]
                        ci += 1
                    nzero = nbits - NONZERO_COUNT[b]
                    nbits -= nzero + 1
                    b ^= 1 << nbits
                    nbits -= fs
                    while nbits < 0:
                        b = (b << 8) | c[ci]
                        ci += 1
                        nbits += 8
                    diff = (nzero << fs) | (b >> nbits)
                    b &= (1 << nbits) - 1
                    if diff & 1:
                        diff = ~(diff >> 1)
                    else:
                        diff >>= 1
                    lastpix = (diff + lastpix) & 0xFFFFFFFF
                    out[i] = lastpix
                    i += 1
    except IndexError as exc:
        raise VerifyError("hit end of compressed byte stream") from exc
    if ci != clen:
        raise VerifyError(f"unused bytes at end of compressed tile ({clen - ci})")
    return out


def open_frame(blob: bytes) -> tuple[dict, int, int]:
    """Check the container; return (table cards, heap offset, heap length)."""
    prim, _, table_off = cards_at(blob, 0)
    if not (prim.get("SIMPLE") is True and prim.get("NAXIS") == 0 and prim.get("EXTEND") is True):
        raise VerifyError("primary HDU is not empty")
    t, raw, data_off = cards_at(blob, table_off)
    want = {"XTENSION": "BINTABLE", "NAXIS1": 8, "NAXIS2": N, "TFIELDS": 1, "ZIMAGE": True,
            "ZBITPIX": 32, "ZNAXIS": 2, "ZNAXIS1": N, "ZNAXIS2": N, "ZTILE1": N, "ZTILE2": 1,
            "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": 32, "ZNAME2": "BYTEPIX", "ZVAL2": 4,
            "CONTENT": "HMI vector component Br", "BUNIT": "Mx/cm^2", "TELESCOP": "SDO/HMI",
            "BLANK": BLANK, "BSCALE": 0.01, "BZERO": 0.0, "QUALITY": 0, "CRPIX1": 2048.5,
            "CRPIX2": 2048.5, "CDELT1": 0.5, "CDELT2": 0.5, "CROTA2": 0.0, "LICENSE": "LICENSE"}
    for k, v in want.items():
        if t.get(k) != v:
            raise VerifyError(f"header {k}={t.get(k)!r} (want {v!r})")
    if "CC0" not in raw["LICENSE"].split("/", 1)[-1]:
        raise VerifyError("LICENSE card lacks the CC0 comment")
    if not str(t.get("SOURCE", "")).startswith("hmi.B_720s["):
        raise VerifyError(f"SOURCE={t.get('SOURCE')!r}")
    for k in ("ZSCALE", "ZZERO", "ZQUANTIZ", "ZBLANK", "THEAP"):
        if k in t:
            raise VerifyError(f"unexpected keyword {k}")
    heap_len = t["PCOUNT"]
    end = data_off + 8 * N + heap_len
    padded_end = data_off + -(-(8 * N + heap_len) // 2880) * 2880
    if padded_end != len(blob) or blob[end:].count(0) != len(blob) - end:
        raise VerifyError("data unit length or padding mismatch")
    if str(word_sum(blob[data_off:])) != str(t["DATASUM"]).strip():
        raise VerifyError("DATASUM mismatch")
    return t, data_off, heap_len


def iter_decoded_rows(blob: bytes, data_off: int, heap_len: int):
    desc = struct.unpack(f">{2 * N}i", blob[data_off:data_off + 8 * N])
    heap = data_off + 8 * N
    for r in range(N):
        n, off = desc[2 * r], desc[2 * r + 1]
        if n < 5 or off < 0 or off + n > heap_len:
            raise VerifyError(f"bad descriptor row {r}")
        row = rice_decode_bytewise(blob[heap + off:heap + off + n], N)
        if sys.byteorder != "little":
            row.byteswap()
        yield row.tobytes()


def decode_frame(blob: bytes) -> tuple[bytes, dict]:
    """Whole-frame decode (self-test helper)."""
    t, data_off, heap_len = open_frame(blob)
    return b"".join(iter_decoded_rows(blob, data_off, heap_len)), t


def check_one(job) -> dict:
    src, fits_path, plan_sha, sample_path, idx = job
    fname = src["filename"]
    blob = Path(fits_path).read_bytes()
    if len(blob) != int(src["size_bytes"]) or hashlib.sha256(blob).hexdigest() != plan_sha:
        raise VerifyError(f"{fname}: size/SHA-256 differs from download_plan")
    if etag(blob, src["etag"]) != src["etag"]:
        raise VerifyError(f"{fname}: ETag mismatch")
    if idx["source_sha256"] != plan_sha:
        raise VerifyError(f"{fname}: index source_sha256 mismatch")
    t, data_off, heap_len = open_frame(blob)
    if t.get("FILENAME", "").lower() != fname.lower() or t.get("T_REC") != src["t_rec"]:
        raise VerifyError(f"{fname}: FILENAME/T_REC mismatch")
    rsun_px = float(t["RSUN_OBS"]) / 0.5
    rout2 = (rsun_px + 2.0) ** 2
    rin = rsun_px - 4.0
    inner_area = inner_blank = 0
    hist: Counter = Counter()
    sha = hashlib.sha256()
    centre_distinct = 0
    with open(sample_path, "rb") as fh:
        for y, row in enumerate(iter_decoded_rows(blob, data_off, heap_len)):
            if fh.read(4 * N) != row:
                raise VerifyError(f"{fname}: emitted sample row {y} differs from independent decode")
            sha.update(row)
            a = array("i", row)
            if sys.byteorder != "little":
                a.byteswap()
            hist.update(a)
            if y == N // 2:
                centre_distinct = len(set(a))
            lead = LEAD_BLANK.match(row).end() // 4
            dy2 = (y - CENTER) ** 2
            if lead < N:
                trail = TRAIL_BLANK.match(row[::-1]).end() // 4
                x0, x1 = lead, N - 1 - trail
                if (x0 - CENTER) ** 2 + dy2 > rout2 or (x1 - CENTER) ** 2 + dy2 > rout2:
                    raise VerifyError(f"{fname}: valid pixel off the disk in row {y} (x {x0}..{x1})")
            if dy2 < rin * rin:
                half = (rin * rin - dy2) ** 0.5
                xa, xb = int(CENTER - half) + 1, int(CENTER + half)
                if xb >= xa:
                    seg = a[xa:xb + 1]
                    inner_area += len(seg)
                    inner_blank += seg.count(BLANK)
        if fh.read(1):
            raise VerifyError(f"{fname}: sample longer than one frame")
    del blob
    if sha.hexdigest() != idx["sample_sha256"]:
        raise VerifyError(f"{fname}: sample_sha256 mismatch")
    if inner_area == 0 or inner_blank > 0.02 * inner_area:
        raise VerifyError(f"{fname}: too many blanks inside the disk ({inner_blank}/{inner_area})")
    blank = hist.pop(BLANK, 0)
    valid = NPIX - blank
    ratio = valid / (math.pi * rsun_px * rsun_px)
    if not 0.97 <= ratio <= 1.002:
        raise VerifyError(f"{fname}: valid area ratio {ratio:.4f}")
    keys = sorted(hist)
    lo, hi = keys[0], keys[-1]
    half_n = (valid + 1) // 2
    acc = 0
    med = None
    for k in keys:
        acc += hist[k]
        if acc >= half_n:
            med = k
            break
    if lo * 0.01 > t["DATAMIN"] + 0.01 or hi * 0.01 < t["DATAMAX"] - 0.01:
        raise VerifyError(f"{fname}: decoded range does not cover DATAMIN/DATAMAX")
    if abs(med * 0.01 - t["DATAMEDN"]) > 5.0:
        raise VerifyError(f"{fname}: decoded median {med * 0.01} vs DATAMEDN {t['DATAMEDN']}")
    if len(hist) < 1000 or hist.most_common(1)[0][1] > 0.01 * valid:
        raise VerifyError(f"{fname}: degenerate valid codes")
    if centre_distinct < 500:
        raise VerifyError(f"{fname}: centre row nearly constant")
    outside16 = sum(c for k, c in hist.items() if k < -32768 or k > 32767)
    got = {"blank_count": blank, "valid_count": valid, "min_valid_code": lo, "max_valid_code": hi,
           "median_valid_code": med, "distinct_valid_codes": len(hist), "max_abs_code": max(-lo, hi),
           "valid_outside_int16": outside16}
    for k, v in got.items():
        if idx.get(k) != v:
            raise VerifyError(f"{fname}: index {k}={idx.get(k)!r} != recomputed {v!r}")
    return {"filename": fname, "blank": blank, "valid": valid, "inner_blank": inner_blank,
            "inner_area": inner_area, "lo": lo, "hi": hi, "median": med, "outside16": outside16}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root, recipe = Path(args.data_dir), Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise VerifyError("manifest must declare exactly the one primary series")
    series = series[0]
    sources = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    plan = {r["filename"]: r["sha256"] for r in csv.DictReader(
        open(root / "downloads" / DATASET_ID / "download_plan.tsv", newline=""), delimiter="\t")}
    index = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl")]
    if len(sources) != EXPECTED_FILES or len(index) != EXPECTED_FILES:
        raise VerifyError(f"expected {EXPECTED_FILES} sources and index rows, got {len(sources)}/{len(index)}")
    by_name = {r["filename"]: r for r in index}
    if set(by_name) != {s["filename"] for s in sources}:
        raise VerifyError("index filenames differ from sources.tsv")
    for s in sources:
        if "_Br_v1.fits" not in s["filename"] or s["quality"] != "0":
            raise VerifyError(f"pinned frame is not a clean Br frame: {s['filename']}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected = sorted(s["filename"].removesuffix(".fits") + ".i32" for s in sources)
    if on_disk != expected:
        raise VerifyError("sample directory contents differ from the pinned list")
    jobs = []
    for s in sources:
        r = by_name[s["filename"]]
        stem = s["filename"].removesuffix(".fits")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * NPIX,
                "value_count": NPIX, "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.i32",
                "blank_value": BLANK, "date": s["date"], "t_rec": s["t_rec"]}
        for k, v in want.items():
            if r.get(k) != v:
                raise VerifyError(f"{s['filename']}: index {k}={r.get(k)!r} (want {v!r})")
        if (root / r["sample_path"]).stat().st_size != 4 * NPIX:
            raise VerifyError(f"{s['filename']}: sample size")
        jobs.append((s, str(root / "downloads" / DATASET_ID / "fits" / s["filename"]),
                     plan[s["filename"]], str(root / r["sample_path"]), r))
    if len({r["sample_sha256"] for r in index}) != len(index):
        raise VerifyError("duplicate samples")
    total = sum(r["sample_size_bytes"] for r in index)
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total:
        raise VerifyError(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} "
                          f"!= realized {len(index)}/{total}")
    if total > 1_000_000_000:
        raise VerifyError("primary output exceeds 1 GB")
    if {s["date"][:4] for s in sources} != YEARS or any(s["date"][4:] != "0101" for s in sources):
        raise VerifyError("scope not realized: one 1 January frame per year 2011..2023")
    workers = max(1, min(4, os.cpu_count() or 1))
    blanks = valid = out16 = 0
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(check_one, jobs):
            blanks += res["blank"]
            valid += res["valid"]
            out16 += res["outside16"]
            print(f"verified {res['filename']} blank={res['blank']} inner_blank={res['inner_blank']}/"
                  f"{res['inner_area']} codes={res['lo']}..{res['hi']} median={res['median']} "
                  f"outside_int16={res['outside16'] / res['valid']:.4%}", flush=True)
    print(f"verify ok samples={len(index)} bytes={total} blank_share={blanks / (len(index) * NPIX):.4f} "
          f"valid_outside_int16={out16 / valid:.4%}")


if __name__ == "__main__":
    try:
        main()
    except VerifyError as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
