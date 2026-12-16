#!/usr/bin/env python3
"""Independent verification of the HMI SHARP mask samples.

Deliberately does not import sharp_fits.py or build.py: it has its own FITS
header walker, its own checksum routine and a byte-wise port of CFITSIO
fits_rdecomp_byte, then:
  * re-derives the expected (record, segment) sample set from sources.tsv and
    the local FITS files under the same missing-value policy as build.py
    (missing file -> skipped; any BLANK pixel (stored 0) -> whole segment file
    skipped; any other code outside the documented set -> fatal);
  * re-decodes every emitted sample and compares it byte for byte;
  * checks every index row, the manifest sample_count / total_size_bytes, the
    acceptance floor, the series code sets (exactly the documented codes over
    the series), non-constancy, and scope (all 61 pinned epochs realized -- the
    62nd queried epoch, 2018-07-01, had no HARP -- and <= 5% of the pinned
    segment files skipped).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "jsoc_hmi_sharp_patch_masks_u8"
SERIES = {"conf_disambig": "conf_disambig_u8"}  # bitmap dropped: undocumented codes 17/18/32
CODES = {"conf_disambig": {0, 50, 60, 90}}
EPOCHS = 61
MAX_SKIP_FRACTION = 0.05
INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count")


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


# ------------------------------------------------------------ Rice (byte-wise)
NONZERO_COUNT = [0] + [v.bit_length() for v in range(1, 256)]


def rice_decode_bytewise(c: bytes, nx: int, nblock: int = 32) -> array:
    """Line-by-line port of CFITSIO fits_rdecomp_byte (fsbits 3, fsmax 6, bbits 8)."""
    clen = len(c)
    if clen < 2:
        raise VerifyError("tile too short")
    lastpix = c[0]
    ci = 1
    b = c[ci]
    ci += 1
    nbits = 8
    out = array("B", bytes(nx))
    i = 0
    try:
        while i < nx:
            nbits -= 3
            while nbits < 0:
                b = (b << 8) | c[ci]
                ci += 1
                nbits += 8
            fs = (b >> nbits) - 1
            b &= (1 << nbits) - 1
            imax = min(i + nblock, nx)
            if fs < 0:
                while i < imax:
                    out[i] = lastpix
                    i += 1
            elif fs == 6:
                while i < imax:
                    k = 8 - nbits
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
                    diff = (diff >> 1) if (diff & 1) == 0 else ~(diff >> 1)
                    lastpix = (diff + lastpix) & 0xFF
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
                    diff = (diff >> 1) if (diff & 1) == 0 else ~(diff >> 1)
                    lastpix = (diff + lastpix) & 0xFF
                    out[i] = lastpix
                    i += 1
    except IndexError as exc:
        raise VerifyError("hit end of compressed byte stream") from exc
    if ci != clen:
        raise VerifyError(f"left over bytes: consumed {ci} of {clen}")
    return out


def decode_segment(blob: bytes) -> tuple[bytes, int, int]:
    prim, pos = cards_at(blob, 0)
    if prim.get("SIMPLE") is not True or prim.get("NAXIS") != 0 or pos != 2880:
        raise VerifyError("unexpected primary HDU")
    h, data = cards_at(blob, pos)
    want = {"XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS1": 8, "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA",
            "ZIMAGE": True, "ZBITPIX": 8, "ZNAXIS": 2, "ZTILE2": 1, "ZCMPTYPE": "RICE_1",
            "ZNAME1": "BLOCKSIZE", "ZVAL1": 32, "ZNAME2": "BYTEPIX", "ZVAL2": 1,
            "BZERO": -128, "BSCALE": 1, "BLANK": 0}
    for k, v in want.items():
        if h.get(k) != v:
            raise VerifyError(f"header {k}={h.get(k)!r} want {v!r}")
    for k in ("ZZERO", "ZSCALE", "ZBLANK", "ZQUANTIZ", "THEAP", "ZNAXIS3"):
        if k in h:
            raise VerifyError(f"unexpected {k}")
    nx, ny = h["ZNAXIS1"], h["ZNAXIS2"]
    if h["ZTILE1"] != nx or h["NAXIS2"] != ny:
        raise VerifyError("tile grid is not one tile per image row")
    heap_len = h["PCOUNT"]
    end = data + 8 * ny + heap_len
    if (end + 2879) // 2880 * 2880 != len(blob) or any(blob[end:]):
        raise VerifyError("file length / padding mismatch")
    if str(word_sum(blob[data:])) != str(h.get("DATASUM")):
        raise VerifyError("DATASUM mismatch")
    if word_sum(blob[pos:]) != 0xFFFFFFFF:
        raise VerifyError("HDU CHECKSUM mismatch")
    maxlen = int(h["TFORM1"].strip()[4:-1])
    heap = data + 8 * ny
    out = bytearray()
    for r in range(ny):
        n, off = struct.unpack_from(">ii", blob, data + 8 * r)
        if not (1 <= n <= maxlen) or off < 0 or off + n > heap_len:
            raise VerifyError(f"bad descriptor row {r}")
        out += rice_decode_bytewise(blob[heap + off:heap + off + n], nx).tobytes()
    return bytes(out), nx, ny


# ------------------------------------------------------------ verification
def date_tag(t_rec: str) -> str:
    return t_rec[:10].replace(".", "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_dir)
    recipe = Path(a.recipe_dir)
    fits_dir = root / "downloads" / DATASET_ID / "fits"
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    sources = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {}
    for r in rows:
        missing = [k for k in INDEX_KEYS if k not in r]
        if missing:
            raise SystemExit(f"index row missing {missing}: {r.get('sample_path')}")
        if r["dataset_id"] != DATASET_ID or r["numeric_kind"] != "uint" or r["bit_width"] != 8 \
                or r["endianness"] != "little" or r["element_size_bytes"] != 1:
            raise SystemExit(f"index row has wrong typing: {r['sample_path']}")
        if r["sample_path"] in by_path:
            raise SystemExit(f"duplicate index row {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected_paths = set()
    skipped = {seg: [] for seg in SERIES}
    totals = {seg: {"samples": 0, "bytes": 0, "hist": {}, "constant": 0} for seg in SERIES}
    epochs = {seg: set() for seg in SERIES}
    for src in sources:
        nx, ny, harp = int(src["nx"]), int(src["ny"]), int(src["harpnum"])
        for seg, sid in SERIES.items():
            fits = fits_dir / f"{date_tag(src['t_rec'])}_harp{harp:05d}_{seg}.fits"
            if not fits.is_file():
                skipped[seg].append((fits.name, "not_downloaded"))
                continue
            blob = fits.read_bytes()
            if len(blob) != int(src[f"{seg}_bytes"]):
                raise SystemExit(f"{fits.name}: size {len(blob)} != pinned {src[seg + '_bytes']}")
            stored, dx, dy = decode_segment(blob)
            if (dx, dy) != (nx, ny):
                raise SystemExit(f"{fits.name}: dims {dx}x{dy} != pinned {nx}x{ny}")
            if 0 in stored:
                skipped[seg].append((fits.name, f"blank_pixels={stored.count(0)}"))
                continue
            phys = bytes(((v - 128) & 0xFF) for v in range(256))
            values = stored.translate(phys)
            present = set(values)
            if not present <= CODES[seg]:
                raise SystemExit(f"{fits.name}: codes outside the documented set: {sorted(present - CODES[seg])}")
            rel = f"samples/{DATASET_ID}/{sid}/{date_tag(src['t_rec'])}_harp{harp:05d}.u8"
            expected_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                raise SystemExit(f"expected sample not indexed: {rel}")
            sample = (root / rel).read_bytes()
            if sample != values:
                raise SystemExit(f"sample bytes differ from independent decode: {rel}")
            if row["series_id"] != sid or row["value_count"] != nx * ny or row["sample_size_bytes"] != nx * ny:
                raise SystemExit(f"index row fields wrong: {rel}")
            if row.get("width") != nx or row.get("height") != ny or row.get("harpnum") != harp \
                    or row.get("t_rec") != src["t_rec"] or row.get("sha256") != hashlib.sha256(values).hexdigest():
                raise SystemExit(f"index row metadata wrong: {rel}")
            t = totals[seg]
            t["samples"] += 1
            t["bytes"] += len(values)
            if len(present) == 1:
                t["constant"] += 1
            for v in present:
                t["hist"][v] = t["hist"].get(v, 0) + values.count(v)
            epochs[seg].add(src["t_rec"])
    extra = set(by_path) - expected_paths
    if extra:
        raise SystemExit(f"index has {len(extra)} unexpected rows, e.g. {sorted(extra)[:3]}")
    on_disk = {f"samples/{DATASET_ID}/{p.parent.name}/{p.name}" for p in (root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != expected_paths:
        raise SystemExit(f"sample directory has stray or missing files: {sorted(on_disk ^ expected_paths)[:5]}")

    series_cfg = {s["id"]: s for s in manifest["series"]}
    all_counts = []
    for seg, sid in SERIES.items():
        t = totals[seg]
        cfg = series_cfg.get(sid)
        if cfg is None:
            raise SystemExit(f"manifest lacks series {sid}")
        if cfg["sample_count"] != t["samples"] or cfg["total_size_bytes"] != t["bytes"]:
            raise SystemExit(f"{sid}: manifest sample_count/total_size_bytes {cfg['sample_count']}/{cfg['total_size_bytes']} "
                             f"!= realized {t['samples']}/{t['bytes']}")
        if set(t["hist"]) != CODES[seg]:
            raise SystemExit(f"{sid}: series code set {sorted(t['hist'])} != documented {sorted(CODES[seg])}")
        if t["constant"] == t["samples"]:
            raise SystemExit(f"{sid}: every sample is constant")
        n_pinned = len(sources)
        if len(skipped[seg]) > MAX_SKIP_FRACTION * n_pinned:
            raise SystemExit(f"{sid}: {len(skipped[seg])} of {n_pinned} pinned files skipped (> {MAX_SKIP_FRACTION:.0%})")
        if len(epochs[seg]) != EPOCHS:
            raise SystemExit(f"{sid}: realized epochs {len(epochs[seg])} != {EPOCHS}")
        fills = {v: round(c / t["bytes"], 4) for v, c in sorted(t["hist"].items())}
        print(f"verify series={sid} samples={t['samples']} bytes={t['bytes']} epochs={len(epochs[seg])} "
              f"constant_samples={t['constant']} skipped={len(skipped[seg])} value_shares={fills}")
        for name, why in skipped[seg]:
            print(f"  skipped {name} {why}")
        all_counts += [r["value_count"] for r in rows if r["series_id"] == sid]
    all_counts.sort()
    median = all_counts[len(all_counts) // 2] if len(all_counts) % 2 else (all_counts[len(all_counts) // 2 - 1] + all_counts[len(all_counts) // 2]) / 2
    total = sum(all_counts)
    if not (total >= 10_000 and median >= 1_000) or total > 1_000_000_000:
        raise SystemExit(f"floor/cap failure: values={total} median={median}")
    print(f"verify ok samples={len(all_counts)} primary_bytes={total} median_values={median}")


if __name__ == "__main__":
    if sys.byteorder != "little":
        raise SystemExit("verify assumes a little-endian host")
    main()
