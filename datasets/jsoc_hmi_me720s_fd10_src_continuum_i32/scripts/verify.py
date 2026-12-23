#!/usr/bin/env python3
"""Independent verification of the hmi.ME_720s_fd10 src_continuum int32 code samples.

Does not import hmi_fits.py or build.py. It re-walks each pinned download with
its own FITS card reader, re-checks size, SHA-256 (fetch_status.tsv), DATASUM
and the HDU CHECKSUM (struct word sums) against the pins in sources.tsv,
requires BSCALE 0.1 / BZERO 0 / BLANK INT_MIN, decodes every RICE_1 tile with a
byte-wise port of CFITSIO fits_rdecomp (32-bit: fsbits 5, fsmax 25, bbits 32),
compares each decoded row with the emitted sample byte for byte, and re-applies
the missing-value policy:
  * BLANK INT_MIN is kept in place (no remapping, BSCALE not applied);
  * per row, the first and last non-BLANK pixel lie inside the pinned limb
    (centre CRPIX - 1, radius RSUN_OBS/CDELT1, + 1 px), rows beyond the limb are
    all BLANK, BLANK pixels inside R - 2 px are <= 0.1% of that inner disk,
    the valid count is within 0.2% of pi R^2 and within 0.1% of INVNPRCS, and
    the four corners are BLANK;
  * non-BLANK codes <= 0 are at most 0.1% of the valid pixels;
then checks non-degeneracy (>= 10,000 distinct on-disk codes, BLANK share
< 0.80, >= 25% of on-disk codes above 65535, on-disk code standard deviation
> 1% of the mean), the index fields and statistics, the manifest totals and the
realized scope (14 epochs, every 9th month 2017-01..2026-10, one processing
regime).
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
from pathlib import Path

DATASET_ID = "jsoc_hmi_me720s_fd10_src_continuum_i32"
SERIES_ID = "src_continuum_code_i32"
N = 4096
NPIX = N * N
BLANK = -2147483648
EXPECTED_FILES = 14
EXPECTED_MONTHS = {f"{(k // 12)}-{k % 12 + 1:02d}" for k in range(2017 * 12, 2017 * 12 + 14 * 9, 9)}
REGIME = ("vfisvcombine FD10 2013 Apr. 30; uses time-dependent HMI filter phase maps",
          "$Id: vfisv.c,v 1.36 2017/10/20 16:36:12 yliu Exp $")
CAP = 1_000_000_000

NONZERO_COUNT = [0] + [b.bit_length() for b in range(1, 256)]


class VerifyError(Exception):
    pass


# ------------------------------------------------------------ FITS reading
def cards_at(blob: bytes, offset: int) -> tuple[dict, int]:
    """Return (values, data offset). First occurrence wins."""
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


# ------------------------------------------------------------ Rice (byte-wise, 32-bit)
def rice_decode_bytewise(c: bytes, nx: int, nblock: int = 32) -> array:
    """Line-by-line port of CFITSIO fits_rdecomp (fsbits 5, fsmax 25, bbits 32); returns array('I')."""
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
    """Check the container; return (table cards, data offset, heap length)."""
    prim, table_off = cards_at(blob, 0)
    if not (prim.get("SIMPLE") is True and prim.get("NAXIS") == 0 and prim.get("EXTEND") is True):
        raise VerifyError("primary HDU is not empty")
    t, data_off = cards_at(blob, table_off)
    want = {"XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS1": 8, "NAXIS2": N, "TFIELDS": 1, "ZIMAGE": True,
            "ZBITPIX": 32, "ZNAXIS": 2, "ZNAXIS1": N, "ZNAXIS2": N, "ZTILE1": N, "ZTILE2": 1,
            "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": 32, "ZNAME2": "BYTEPIX", "ZVAL2": 4,
            "BLANK": BLANK, "BSCALE": 0.1, "BZERO": 0.0, "TTYPE1": "COMPRESSED_DATA"}
    for k, v in want.items():
        got = t.get(k)
        if isinstance(v, float):
            ok = isinstance(got, (int, float)) and not isinstance(got, bool) and float(got) == v
        else:
            ok = got == v and type(got) is type(v)
        if not ok:
            raise VerifyError(f"header {k}={got!r} (want {v!r})")
    for k in ("ZSCALE", "ZZERO", "ZQUANTIZ", "ZBLANK", "THEAP", "ZNAXIS3", "TFORM2"):
        if k in t:
            raise VerifyError(f"unexpected keyword {k}")
    heap_len = t["PCOUNT"]
    end = data_off + 8 * N + heap_len
    padded_end = data_off + -(-(8 * N + heap_len) // 2880) * 2880
    if padded_end != len(blob) or blob[end:].count(0) != len(blob) - end:
        raise VerifyError("data unit length or padding mismatch")
    if str(word_sum(blob[data_off:])) != str(t["DATASUM"]).strip():
        raise VerifyError("DATASUM mismatch")
    if word_sum(blob[table_off:]) != 0xFFFFFFFF:
        raise VerifyError("HDU CHECKSUM mismatch")
    return t, data_off, heap_len


def iter_decoded_rows(blob: bytes, data_off: int, heap_len: int):
    """Yield array('i') rows of signed int32 codes."""
    desc = struct.unpack(f">{2 * N}i", blob[data_off:data_off + 8 * N])
    heap = data_off + 8 * N
    for r in range(N):
        n, off = desc[2 * r], desc[2 * r + 1]
        if n < 5 or off < 0 or off + n > heap_len:
            raise VerifyError(f"bad descriptor row {r}")
        u = rice_decode_bytewise(blob[heap + off:heap + off + n], N)
        yield array("i", u.tobytes())


def decode_frame(blob: bytes) -> tuple[bytes, dict]:
    """Whole-frame decode to little-endian int32 bytes (self-test helper)."""
    t, data_off, heap_len = open_frame(blob)
    rows = []
    for row in iter_decoded_rows(blob, data_off, heap_len):
        if sys.byteorder != "little":
            row.byteswap()
        rows.append(row.tobytes())
    return b"".join(rows), t


# ------------------------------------------------------------ per-sample check
def check_one(job) -> dict:
    root, src, idx, fetch_sha = job
    root = Path(root)
    tag = src["t_rec"][:10].replace(".", "")
    fits = root / "downloads" / DATASET_ID / "fits" / f"{tag}_src_continuum.fits"
    blob = fits.read_bytes()
    if len(blob) != int(src["src_continuum_bytes"]):
        raise VerifyError(f"{fits.name}: size mismatch")
    sha = hashlib.sha256(blob).hexdigest()
    if sha != idx["source_sha256"] or (fetch_sha and sha != fetch_sha):
        raise VerifyError(f"{fits.name}: sha256 differs from index / fetch_status")
    t, data_off, heap_len = open_frame(blob)
    if str(t["DATASUM"]).strip() != src["datasum"] or str(t["CHECKSUM"]).strip() != src["checksum"]:
        raise VerifyError(f"{fits.name}: DATASUM/CHECKSUM differ from sources.tsv")
    sample = (root / idx["sample_path"]).read_bytes()
    if len(sample) != 4 * NPIX:
        raise VerifyError(f"{idx['sample_path']}: size {len(sample)}")
    cx, cy = float(src["crpix1"]) - 1.0, float(src["crpix2"]) - 1.0
    R = float(src["rsun_obs"]) / float(src["cdelt1"])
    blank = inside_blank = inner = 0
    distinct: set = set()
    vmin, vmax = None, None
    s1 = s2 = 0
    above = nonpos = 0
    corners = []
    for y, row in enumerate(iter_decoded_rows(blob, data_off, heap_len)):
        le = array("i", row)
        if sys.byteorder != "little":
            le.byteswap()
        if le.tobytes() != sample[16384 * y:16384 * (y + 1)]:
            raise VerifyError(f"{idx['sample_path']}: row {y} differs from the independent decode")
        if y in (0, N - 1):
            corners += [row[0], row[N - 1]]
        dy = abs(y - cy)
        first = next((x for x in range(N) if row[x] != BLANK), None)
        if first is None:
            blank += N
            if dy < R - 2:
                raise VerifyError(f"{idx['sample_path']}: row {y} inside the disk is all BLANK")
            continue
        last = next(x for x in range(N - 1, -1, -1) if row[x] != BLANK)
        for x in (first, last):
            if math.hypot(x - cx, y - cy) > R + 1.0:
                raise VerifyError(f"{idx['sample_path']}: non-BLANK pixel ({x},{y}) beyond the limb")
        vals = [v for v in row if v != BLANK]
        blank += N - len(vals)
        if dy < R - 2:
            h = math.sqrt((R - 2) ** 2 - dy * dy)
            a, b = math.floor(cx - h) + 1, math.ceil(cx + h)
            inner += b - a
            inside_blank += sum(1 for v in row[a:b] if v == BLANK)
        distinct.update(vals)
        lo, hi = min(vals), max(vals)
        vmin = lo if vmin is None or lo < vmin else vmin
        vmax = hi if vmax is None or hi > vmax else vmax
        s1 += sum(vals)
        s2 += sum(v * v for v in vals)
        above += sum(1 for v in vals if v > 65535)
        nonpos += sum(1 for v in vals if v <= 0)
    valid = NPIX - blank
    area = valid / (math.pi * R * R)
    invn = int(src["invnprcs"])
    mean = s1 / valid
    std = math.sqrt(max(s2 / valid - mean * mean, 0.0))
    problems = []
    if set(corners) != {BLANK}:
        problems.append("corners not BLANK")
    if inside_blank > 0.001 * max(inner, 1):
        problems.append(f"{inside_blank} BLANK pixels inside the limb")
    if not 0.998 <= area <= 1.002:
        problems.append(f"valid/area {area:.5f}")
    if abs(valid - invn) > 0.001 * invn:
        problems.append(f"valid {valid} vs INVNPRCS {invn}")
    if nonpos > 0.001 * valid:
        problems.append(f"{nonpos} non-positive codes")
    if len(distinct) < 10_000 or blank / NPIX >= 0.80 or above < 0.25 * valid or std <= 0.01 * mean:
        problems.append(f"degenerate: distinct={len(distinct)} blank_share={blank / NPIX:.3f} "
                        f"above65535={above / valid:.3f} std/mean={std / mean:.4f}")
    if problems:
        raise VerifyError(f"{idx['sample_path']}: " + "; ".join(problems))
    checks = {
        "blank_pixels": blank, "valid_pixels": valid, "blank_inside_limb": inside_blank,
        "nonblank_beyond_limb": 0, "min_valid_code": vmin, "max_valid_code": vmax,
        "min": BLANK if blank else vmin, "max": vmax,
        "distinct_valid_codes": len(distinct), "valid_codes_above_65535": above,
        "nonpositive_valid_codes": nonpos, "invnprcs": invn,
        "sha256": hashlib.sha256(sample).hexdigest(),
    }
    for k, v in checks.items():
        if idx.get(k) != v:
            raise VerifyError(f"{idx['sample_path']}: index field {k}={idx.get(k)!r} differs from the recount {v!r}")
    if abs(idx["mean_valid_code"] - mean) > 0.01:
        raise VerifyError(f"{idx['sample_path']}: index mean differs from the recount")
    return {"path": idx["sample_path"], "valid": valid, "invnprcs": invn, "area": area, "min": vmin, "max": vmax,
            "mean": mean, "std": std, "distinct": len(distinct), "above": above / valid, "nonpos": nonpos}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--jobs", type=int, default=min(7, os.cpu_count() or 1))
    a = ap.parse_args()
    root, recipe = Path(a.data_dir), Path(a.recipe_dir)

    pin = re.search(r'^SOURCES_SHA256="([0-9a-f]{64})"', (recipe / "download.sh").read_text(), re.M)
    if not pin or hashlib.sha256((recipe / "sources.tsv").read_bytes()).hexdigest() != pin.group(1):
        raise SystemExit("sources.tsv does not match the sha256 pinned in download.sh")
    sources = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    if len(sources) != EXPECTED_FILES or {s["target_month"] for s in sources} != EXPECTED_MONTHS:
        raise SystemExit("scope: sources.tsv does not list exactly the 14 9-monthly epochs 2017-01..2026-10")
    for s in sources:
        if (not re.fullmatch(r"20\d\d\.\d\d\.0[1-7]_00:00:00_TAI", s["t_rec"]) or s["quality"] != "0x00000000"
                or s["t_rec"][:7].replace(".", "-") != s["target_month"]):
            raise SystemExit(f"scope: bad pin {s['t_rec']} {s['quality']}")
        if (s["invcodev"], s["codever4"]) != REGIME:
            raise SystemExit(f"scope: {s['t_rec']} outside the pinned processing regime")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in open(index_path)]
    by_trec = {r["t_rec"]: r for r in rows}
    if len(rows) != EXPECTED_FILES or set(by_trec) != {s["t_rec"] for s in sources}:
        raise SystemExit(f"index has {len(rows)} rows / wrong epochs")
    fetch = {}
    fs = root / "downloads" / DATASET_ID / "fetch_status.tsv"
    if fs.is_file():
        for r in csv.DictReader(open(fs, newline=""), delimiter="\t"):
            fetch[r["filename"]] = r["sha256"] if r["status"] == "ok" else ""
    for r in rows:
        tag = r["t_rec"][:10].replace(".", "")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * NPIX,
                "value_count": NPIX, "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{tag}.i32"}
        for k, v in want.items():
            if r.get(k) != v:
                raise SystemExit(f"index {tag}: {k}={r.get(k)!r} (want {v!r})")
    sample_dir = root / "samples" / DATASET_ID
    on_disk = sorted(p.relative_to(root).as_posix() for p in sample_dir.rglob("*") if p.is_file())
    if on_disk != sorted(r["sample_path"] for r in rows):
        raise SystemExit("sample files on disk differ from the index")

    jobs = [(str(root), s, by_trec[s["t_rec"]],
             fetch.get(f"{s['t_rec'][:10].replace('.', '')}_src_continuum.fits", "")) for s in sources]
    with cf.ProcessPoolExecutor(max_workers=a.jobs) as ex:
        results = list(ex.map(check_one, jobs))
    for r in results:
        print(f"ok {r['path']} valid={r['valid']} (INVNPRCS {r['invnprcs']}) valid/area={r['area']:.5f} "
              f"codes={r['min']}..{r['max']} mean={r['mean']:.1f} std={r['std']:.1f} distinct={r['distinct']} "
              f"above65535={r['above']:.3f} nonpos={r['nonpos']}")
    shas = [by_trec[s["t_rec"]]["sha256"] for s in sources]
    if len(set(shas)) != len(shas):
        raise SystemExit("duplicate samples")

    man = tomllib.loads((recipe / "manifest.toml").read_text())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise SystemExit(f"manifest must declare exactly one primary series {SERIES_ID}")
    total = sum(r["sample_size_bytes"] for r in rows)
    if prim[0]["sample_count"] != len(rows) or prim[0]["total_size_bytes"] != total:
        raise SystemExit("manifest sample_count / total_size_bytes differ from the realized output")
    if prim[0]["bit_width"] != 32 or prim[0]["numeric_kind"] != "int":
        raise SystemExit("manifest width / kind mismatch")
    if total > CAP or total < 100_000 or NPIX < 1000:
        raise SystemExit("primary floor / cap violated")
    print(f"verify ok series={SERIES_ID} samples={len(rows)} bytes={total}")


if __name__ == "__main__":
    main()
