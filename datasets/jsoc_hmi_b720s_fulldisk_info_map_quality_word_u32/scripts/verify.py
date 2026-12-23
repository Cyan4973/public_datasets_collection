#!/usr/bin/env python3
"""Independent verification of the hmi.B_720s info_map uint32 word samples.

Does not import hmi_fits.py or build.py. It re-walks each pinned download with
its own FITS card reader, re-checks size, SHA-256 (fetch_status.tsv), DATASUM
and the HDU CHECKSUM (struct word sums) against the pins in sources.tsv,
decodes every RICE_1 tile with a byte-wise port of CFITSIO fits_rdecomp
(32-bit: fsbits 5, fsmax 25, bbits 32), compares each decoded row with the
emitted sample byte for byte, and re-applies the missing-value policy:
  * the FITS BLANK INT_MIN is kept as the word 0x80000000 (no remapping);
  * per row, the first and last non-missing pixel lie inside the pinned limb
    (centre CRPIX - 1, radius RSUN_OBS/CDELT1, + 1 px), rows beyond the limb are
    all-missing, missing words inside R - 2 px are <= 0.1% of that inner disk,
    and the valid count is within 0.2% of pi R^2;
  * bit 31 only as the exact word 0x80000000 or as a limb-tagged missing word
    0x80000000 | {1,3,7} lying R - 4 .. R + 1 px from the centre (<= 1000 per
    image), no bit outside 0xFF000007, disambiguation class (bits 0-2) of the
    non-0x80000000 words in {0,1,3,7};
then checks non-degeneracy (>= 8 distinct words, modal share < 0.80, at least
four distinct top nibbles and three disambiguation classes on disk), the index
fields and statistics, the manifest totals and the realized scope (14 epochs,
1 Apr / 1 Oct only, one processing regime).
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

DATASET_ID = "jsoc_hmi_b720s_fulldisk_info_map_quality_word_u32"
SERIES_ID = "info_map_word_u32"
N = 4096
NPIX = N * N
MISSING = 0x80000000
DOC_MASK = 0xFF000007
EXPECTED_FILES = 14
EXPECTED_MONTHS = {f"{y}-{m:02d}" for y in range(2020, 2027) for m in (4, 10)}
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
    """Check the container; return (table cards, data offset, heap length)."""
    prim, table_off = cards_at(blob, 0)
    if not (prim.get("SIMPLE") is True and prim.get("NAXIS") == 0 and prim.get("EXTEND") is True):
        raise VerifyError("primary HDU is not empty")
    t, data_off = cards_at(blob, table_off)
    want = {"XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS1": 8, "NAXIS2": N, "TFIELDS": 1, "ZIMAGE": True,
            "ZBITPIX": 32, "ZNAXIS": 2, "ZNAXIS1": N, "ZNAXIS2": N, "ZTILE1": N, "ZTILE2": 1,
            "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": 32, "ZNAME2": "BYTEPIX", "ZVAL2": 4,
            "BLANK": -2147483648, "TTYPE1": "COMPRESSED_DATA"}
    for k, v in want.items():
        if t.get(k) != v:
            raise VerifyError(f"header {k}={t.get(k)!r} (want {v!r})")
    for k in ("ZSCALE", "ZZERO", "ZQUANTIZ", "ZBLANK", "THEAP", "BZERO", "BSCALE", "ZNAXIS3", "TFORM2"):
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
    desc = struct.unpack(f">{2 * N}i", blob[data_off:data_off + 8 * N])
    heap = data_off + 8 * N
    for r in range(N):
        n, off = desc[2 * r], desc[2 * r + 1]
        if n < 5 or off < 0 or off + n > heap_len:
            raise VerifyError(f"bad descriptor row {r}")
        yield rice_decode_bytewise(blob[heap + off:heap + off + n], N)


def decode_frame(blob: bytes) -> tuple[bytes, dict]:
    """Whole-frame decode to little-endian uint32 bytes (self-test helper)."""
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
    fits = root / "downloads" / DATASET_ID / "fits" / f"{tag}_info_map.fits"
    blob = fits.read_bytes()
    if len(blob) != int(src["info_map_bytes"]):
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
    hist: Counter = Counter()
    beyond = inside_missing = inner = 0
    for y, row in enumerate(iter_decoded_rows(blob, data_off, heap_len)):
        le = row if sys.byteorder == "little" else array("I", row)
        if sys.byteorder != "little":
            le.byteswap()
        if le.tobytes() != sample[16384 * y:16384 * (y + 1)]:
            raise VerifyError(f"{idx['sample_path']}: row {y} differs from the independent decode")
        hist.update(row)
        dy = abs(y - cy)
        # first / last non-missing pixel of the row
        first = next((x for x in range(N) if row[x] != MISSING), None)
        if first is None:
            if dy < R - 2:
                raise VerifyError(f"{idx['sample_path']}: row {y} inside the disk is all missing")
            continue
        last = next(x for x in range(N - 1, -1, -1) if row[x] != MISSING)
        for x in (first, last):
            if math.hypot(x - cx, y - cy) > R + 1.0:
                raise VerifyError(f"{idx['sample_path']}: non-missing pixel ({x},{y}) beyond the limb")
        if dy < R - 2:
            h = math.sqrt((R - 2) ** 2 - dy * dy)
            a, b = math.floor(cx - h) + 1, math.ceil(cx + h)
            inner += b - a
            inside_missing += sum(1 for v in row[a:b] if v == MISSING)
    missing = hist.get(MISSING, 0)
    area = (NPIX - missing) / (math.pi * R * R)
    problems = []
    if any(w & ~DOC_MASK & 0xFFFFFFFF for w in hist):
        problems.append("undocumented bits")
    tagged = sorted(w for w in hist if w & MISSING and w != MISSING)
    if set(tagged) - {MISSING | 1, MISSING | 3, MISSING | 7}:
        problems.append(f"bit 31 combined with other bits {[hex(w) for w in tagged]}")
    n_tagged = sum(hist[w] for w in tagged)
    tagged_dr = []
    if tagged:
        # independent location: scan the emitted sample (already byte-equal to the decode)
        words = array("I", sample)
        if sys.byteorder != "little":
            words.byteswap()
        want = set(tagged)
        for i, v in enumerate(words):
            if v in want:
                y, x = divmod(i, N)
                tagged_dr.append(math.hypot(x - cx, y - cy) - R)
        if len(tagged_dr) != n_tagged:
            problems.append("limb-tagged word count mismatch")
        if any(not -4.0 <= d <= 1.0 for d in tagged_dr):
            problems.append(f"limb-tagged missing words off the limb ring {min(tagged_dr):.3f}..{max(tagged_dr):.3f}")
        if n_tagged > 1000:
            problems.append(f"{n_tagged} limb-tagged missing words")
    low = Counter()
    nib = Counter()
    for w, c in hist.items():
        if w != MISSING:
            low[w & 7] += c
            nib[w >> 28] += c
    if set(low) - {0, 1, 3, 7}:
        problems.append(f"disambiguation classes {sorted(low)}")
    if inside_missing > 0.001 * max(inner, 1):
        problems.append(f"{inside_missing} missing words inside the limb")
    if not 0.998 <= area <= 1.002:
        problems.append(f"valid/area {area:.5f}")
    modal = max(hist.values()) / NPIX
    if len(hist) < 8 or modal >= 0.80:
        problems.append(f"degenerate: distinct={len(hist)} modal={modal:.3f}")
    if len([k for k in nib if nib[k] > 1000]) < 4 or len([k for k in low if low[k] > 1000]) < 3:
        problems.append(f"too few populated top nibbles {dict(nib)} or disambiguation classes {dict(low)}")
    if problems:
        raise VerifyError(f"{idx['sample_path']}: " + "; ".join(problems))
    # index statistics must match the independent recount
    bits = [sum(c for w, c in hist.items() if (w >> k) & 1) for k in range(32)]
    checks = {
        "word_histogram": {f"0x{k:08x}": v for k, v in sorted(hist.items())},
        "bit_counts": {str(k): c for k, c in enumerate(bits) if c},
        "disambig_class_ondisk": {str(k): v for k, v in sorted(low.items())},
        "missing_word_pixels": missing, "min": min(hist), "max": max(hist), "distinct_words": len(hist),
        "missing_inside_limb": inside_missing, "nonmissing_beyond_limb": beyond,
        "limb_tagged_missing_words": n_tagged,
        "limb_tagged_dr_px": [round(min(tagged_dr), 4), round(max(tagged_dr), 4)] if tagged_dr else None,
        "sha256": hashlib.sha256(sample).hexdigest(),
    }
    for k, v in checks.items():
        if idx.get(k) != v:
            raise VerifyError(f"{idx['sample_path']}: index field {k} differs from the recount")
    return {"path": idx["sample_path"], "missing": missing, "distinct": len(hist), "modal": modal,
            "bits": bits, "low": dict(low), "area": area}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--jobs", type=int, default=min(7, os.cpu_count() or 1))
    a = ap.parse_args()
    root, recipe = Path(a.data_dir), Path(a.recipe_dir)

    # sources.tsv: pinned sha, scope, regime, disjoint epochs
    pin = re.search(r'^SOURCES_SHA256="([0-9a-f]{64})"', (recipe / "download.sh").read_text(), re.M)
    if not pin or hashlib.sha256((recipe / "sources.tsv").read_bytes()).hexdigest() != pin.group(1):
        raise SystemExit("sources.tsv does not match the sha256 pinned in download.sh")
    sources = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    if len(sources) != EXPECTED_FILES or {s["target_month"] for s in sources} != EXPECTED_MONTHS:
        raise SystemExit("scope: sources.tsv does not list exactly the 14 1-Apr/1-Oct epochs 2020-04..2026-10")
    for s in sources:
        if not re.fullmatch(r"20\d\d\.(04|10)\.0[1-7]_00:00:00_TAI", s["t_rec"]) or s["quality"] != "0x00000000":
            raise SystemExit(f"scope: bad pin {s['t_rec']} {s['quality']}")
    if len({(s["invcodev"], s["codever5"], s["ambcodev"], s["ambgmtry"], s["ambnerod"]) for s in sources}) != 1:
        raise SystemExit("scope: more than one processing regime")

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
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * NPIX,
                "value_count": NPIX, "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{tag}.u32"}
        for k, v in want.items():
            if r.get(k) != v:
                raise SystemExit(f"index {tag}: {k}={r.get(k)!r} (want {v!r})")
    sample_dir = root / "samples" / DATASET_ID
    on_disk = sorted(p.relative_to(root).as_posix() for p in sample_dir.rglob("*") if p.is_file())
    if on_disk != sorted(r["sample_path"] for r in rows):
        raise SystemExit("sample files on disk differ from the index")

    jobs = [(str(root), s, by_trec[s["t_rec"]], fetch.get(f"{s['t_rec'][:10].replace('.', '')}_info_map.fits", ""))
            for s in sources]
    with cf.ProcessPoolExecutor(max_workers=a.jobs) as ex:
        results = list(ex.map(check_one, jobs))
    for r in results:
        print(f"ok {r['path']} distinct={r['distinct']} modal={r['modal']:.3f} missing={r['missing']} "
              f"valid/area={r['area']:.5f} disambig={r['low']}")

    # pooled checks: the series uses the upper bytes and several flag bits
    tot = [sum(r["bits"][k] for r in results) for k in range(32)]
    for k in (0, 1, 2, 28, 29, 30, 31):
        if tot[k] == 0:
            raise SystemExit(f"bit {k} never set in the series")

    # manifest consistency
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series info_map_word_u32")
    total = sum(r["sample_size_bytes"] for r in rows)
    if prim[0]["sample_count"] != len(rows) or prim[0]["total_size_bytes"] != total:
        raise SystemExit("manifest sample_count / total_size_bytes differ from the realized output")
    if prim[0]["bit_width"] != 32 or prim[0]["numeric_kind"] != "uint":
        raise SystemExit("manifest width / kind mismatch")
    if total > CAP or total < 100_000 or NPIX < 1000:
        raise SystemExit("primary floor / cap violated")
    print(f"verify ok series={SERIES_ID} samples={len(rows)} bytes={total} "
          f"bit_shares={ {k: round(tot[k] / (NPIX * len(rows)), 4) for k in range(32) if tot[k]} }")


if __name__ == "__main__":
    main()
