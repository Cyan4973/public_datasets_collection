#!/usr/bin/env python3
"""Independent verification of the SDO/HMI Dopplergram int16 samples.

Does not import hmi_fits.py or build.py. It re-walks each pinned download with
its own FITS card reader, re-checks SHA-256 (download_plan.tsv), the S3 ETag
and the DATASUM (struct word sums), decodes every RICE_1 tile with a byte-wise
port of CFITSIO fits_rdecomp_short, byte-compares each emitted sample, and
re-applies the missing-value policy:
  * BLANK -32768 is kept as stored; non-blank count == DATAVALS exactly and
    MISSVALS == TOTVALS - DATAVALS;
  * every non-blank pixel lies within RSUN_OBS/0.5 + 2 px of the image centre
    (CRPIX 2048.5), i.e. the blanks are the off-disk mask, and blanks inside
    RSUN - 4 px are at most 2% of that inner disk;
then checks degeneracy, index fields, manifest totals and the realized scope.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "nasa_heliocloud_sdo_hmi_dopplergram_i16"
SERIES_ID = "hmi_v_dopplergram_code_i16"
N = 4096
NPIX = N * N
BLANK = -32768
CENTER = 2047.5  # zero-based pixel coordinate of CRPIX 2048.5
EXPECTED_FILES = 25
MIN_YEARS = 13
PART = 8 * 1024 * 1024

NONZERO_COUNT = [0] + [b.bit_length() for b in range(1, 256)]
LEAD_BLANK = re.compile(rb"(?:\x00\x80)*")      # -32768 little-endian
TRAIL_BLANK = re.compile(rb"(?:\x80\x00)*")     # same, on reversed bytes


class VerifyError(Exception):
    pass


# ------------------------------------------------------------ FITS reading
def cards_at(blob: bytes, offset: int) -> tuple[dict, int]:
    out: dict = {}
    pos = offset
    while pos + 2880 <= len(blob):
        for i in range(36):
            text = blob[pos + 80 * i:pos + 80 * (i + 1)].decode("ascii")
            key = text[:8].strip()
            if key == "END":
                return out, pos + 2880
            if text[8:10] != "= " or key in out:
                continue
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


# ------------------------------------------------------------ Rice (byte-wise)
def rice_decode_bytewise(c: bytes, nx: int, nblock: int = 32) -> array:
    """Line-by-line port of CFITSIO fits_rdecomp_short (fsbits 4, fsmax 14, bbits 16)."""
    clen = len(c)
    if clen < 3:
        raise VerifyError("tile too short")
    lastpix = (c[0] << 8) | c[1]
    ci = 2
    b = c[ci]
    ci += 1
    nbits = 8
    out = array("H", bytes(2 * nx))
    i = 0
    try:
        while i < nx:
            nbits -= 4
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
            elif fs == 14:
                while i < imax:
                    k = 16 - nbits
                    diff = b << k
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
                    lastpix = (diff + lastpix) & 0xFFFF
                    out[i] = lastpix
                    i += 1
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
                    lastpix = (diff + lastpix) & 0xFFFF
                    out[i] = lastpix
                    i += 1
    except IndexError as exc:
        raise VerifyError("hit end of compressed byte stream") from exc
    if ci != clen:
        raise VerifyError(f"unused bytes at end of compressed tile ({clen - ci})")
    return out


def decode_frame(blob: bytes) -> tuple[bytes, dict]:
    prim, table_off = cards_at(blob, 0)
    if not (prim.get("SIMPLE") is True and prim.get("NAXIS") == 0 and prim.get("EXTEND") is True):
        raise VerifyError("primary HDU is not empty")
    t, data_off = cards_at(blob, table_off)
    want = {"XTENSION": "BINTABLE", "NAXIS1": 8, "NAXIS2": N, "TFIELDS": 1, "ZIMAGE": True,
            "ZBITPIX": 16, "ZNAXIS": 2, "ZNAXIS1": N, "ZNAXIS2": N, "ZTILE1": N, "ZTILE2": 1,
            "ZCMPTYPE": "RICE_1", "ZVAL1": 32, "ZVAL2": 2, "CONTENT": "DOPPLERGRAM", "BUNIT": "m/s",
            "TELESCOP": "SDO/HMI", "BLANK": BLANK, "BSCALE": 0.5, "BZERO": 0.0, "QUALITY": 0,
            "PROC_LEV": "level_2HC", "CRPIX1": 2048.5, "CRPIX2": 2048.5, "CDELT1": 0.5, "CROTA2": 0.0}
    for k, v in want.items():
        if t.get(k) != v:
            raise VerifyError(f"header {k}={t.get(k)!r} (want {v!r})")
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
    desc = struct.unpack(f">{2 * N}i", blob[data_off:data_off + 8 * N])
    heap = data_off + 8 * N
    frame = bytearray()
    for r in range(N):
        n, off = desc[2 * r], desc[2 * r + 1]
        if n < 3 or off < 0 or off + n > heap_len:
            raise VerifyError(f"bad descriptor row {r}")
        row = rice_decode_bytewise(blob[heap + off:heap + off + n], N)
        if sys.byteorder != "little":
            row.byteswap()
        frame += row.tobytes()
    return bytes(frame), t


def disk_check(raw: bytes, rsun_px: float) -> dict:
    """Blank geometry: returns counts; raises if a valid pixel lies off the disk."""
    rout2 = (rsun_px + 2.0) ** 2
    rin = rsun_px - 4.0
    inner_area = 0
    inner_blank = 0
    a = array("h")
    for y in range(N):
        row = raw[2 * N * y:2 * N * (y + 1)]
        lead = LEAD_BLANK.match(row).end() // 2
        dy2 = (y - CENTER) ** 2
        if lead < N:
            trail = TRAIL_BLANK.match(row[::-1]).end() // 2
            x0, x1 = lead, N - 1 - trail
            if (x0 - CENTER) ** 2 + dy2 > rout2 or (x1 - CENTER) ** 2 + dy2 > rout2:
                raise VerifyError(f"valid pixel off the disk in row {y} (x {x0}..{x1})")
        if dy2 < rin * rin:
            half = (rin * rin - dy2) ** 0.5
            xa, xb = int(CENTER - half) + 1, int(CENTER + half)
            if xb >= xa:
                a = array("h", row[2 * xa:2 * (xb + 1)])
                if sys.byteorder != "little":
                    a.byteswap()
                inner_area += len(a)
                inner_blank += a.count(BLANK)
    if inner_area == 0 or inner_blank > 0.02 * inner_area:
        raise VerifyError(f"too many blanks inside the disk ({inner_blank}/{inner_area})")
    return {"inner_area": inner_area, "inner_blank": inner_blank}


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
    raw, t = decode_frame(blob)
    del blob
    if t.get("FILENAME") != fname or t.get("T_REC") != src["t_rec"]:
        raise VerifyError(f"{fname}: FILENAME/T_REC mismatch")
    sample = Path(sample_path).read_bytes()
    if sample != raw:
        raise VerifyError(f"{fname}: emitted sample differs from independent decode")
    if hashlib.sha256(sample).hexdigest() != idx["sample_sha256"]:
        raise VerifyError(f"{fname}: sample_sha256 mismatch")
    a = array("h", raw)
    if sys.byteorder != "little":
        a.byteswap()
    blank = a.count(BLANK)
    valid = NPIX - blank
    if valid != t["DATAVALS"] or t["TOTVALS"] - t["DATAVALS"] != t["MISSVALS"]:
        raise VerifyError(f"{fname}: blank policy: valid={valid} DATAVALS={t['DATAVALS']} "
                          f"TOTVALS={t['TOTVALS']} MISSVALS={t['MISSVALS']}")
    geo = disk_check(raw, float(t["RSUN_OBS"]) / 0.5)
    hist = Counter(a)
    del hist[BLANK]
    lo, hi = min(hist), max(hist)
    half = (valid + 1) // 2
    acc = 0
    med = None
    for k in sorted(hist):
        acc += hist[k]
        if acc >= half:
            med = k
            break
    if lo * 0.5 > t["DATAMIN"] + 0.25 or hi * 0.5 < t["DATAMAX"] - 0.25:
        raise VerifyError(f"{fname}: decoded range does not cover DATAMIN/DATAMAX")
    if abs(med * 0.5 - t["DATAMEDN"]) > 25.0:
        raise VerifyError(f"{fname}: decoded median {med * 0.5} vs DATAMEDN {t['DATAMEDN']}")
    if len(hist) < 1000:
        raise VerifyError(f"{fname}: only {len(hist)} distinct valid codes")
    centre_row = a[N * (N // 2):N * (N // 2 + 1)]
    if len(set(centre_row)) < 500:
        raise VerifyError(f"{fname}: centre row nearly constant")
    got = {"blank_count": blank, "valid_count": valid, "min_valid_code": lo, "max_valid_code": hi,
           "median_valid_code": med, "distinct_valid_codes": len(hist), "missvals": t["MISSVALS"]}
    for k, v in got.items():
        if idx.get(k) != v:
            raise VerifyError(f"{fname}: index {k}={idx.get(k)!r} != recomputed {v!r}")
    return {"filename": fname, "blank": blank, "inner_blank": geo["inner_blank"],
            "inner_area": geo["inner_area"], "lo": lo, "hi": hi, "median": med}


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
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected = sorted(s["filename"].removesuffix(".fits") + ".i16" for s in sources)
    if on_disk != expected:
        raise VerifyError("sample directory contents differ from the pinned list")
    jobs = []
    for s in sources:
        r = by_name[s["filename"]]
        stem = s["filename"].removesuffix(".fits")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * NPIX,
                "value_count": NPIX, "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.i16",
                "blank_value": BLANK, "date": s["date"], "t_rec": s["t_rec"]}
        for k, v in want.items():
            if r.get(k) != v:
                raise VerifyError(f"{s['filename']}: index {k}={r.get(k)!r} (want {v!r})")
        if (root / r["sample_path"]).stat().st_size != 2 * NPIX:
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
    years = {s["date"][:4] for s in sources}
    if len(years) < MIN_YEARS or min(s["date"] for s in sources) != "20100701" or \
            max(s["date"] for s in sources) != "20220701":
        raise VerifyError(f"scope not realized: years={sorted(years)}")
    workers = max(1, min(4, os.cpu_count() or 1))
    blanks = 0
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(check_one, jobs):
            blanks += res["blank"]
            print(f"verified {res['filename']} blank={res['blank']} inner_blank={res['inner_blank']}/"
                  f"{res['inner_area']} codes={res['lo']}..{res['hi']} median={res['median']}", flush=True)
    print(f"verify ok samples={len(index)} bytes={total} blank_share={blanks / (len(index) * NPIX):.4f}")


if __name__ == "__main__":
    try:
        main()
    except VerifyError as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
