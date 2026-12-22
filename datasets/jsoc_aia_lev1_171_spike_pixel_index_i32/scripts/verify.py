#!/usr/bin/env python3
"""Independent verification of the AIA 171 A spike pixel-address samples.

Does NOT import aia_spikes.py. Re-derives every emitted sample from the local
FITS file with its own header walker, its own ones-complement checksum and a
byte-wise port of CFITSIO fits_rdecomp (32-bit Rice, FSBITS 5, FSMAX 25),
then re-checks:
  * index rows (fields, paths, sizes, value counts, min/max, runs) against the
    re-derived bytes, and the manifest sample_count / total_size_bytes;
  * the shared missing-value / policy rules (same as build.py): BLANK
    (-2147483648) or an address outside 0..16777215 in row 0, ZNAXIS1 !=
    pinned NSPIKES, or more than 3 ascending runs (a different despike pass
    structure) -> record skipped; unfetched records -> skipped;
  * scope: at most 5% of the pinned records missing, every calendar year
    2010..2026 realized, every emitted sample non-constant and the series
    spanning the CCD address domain.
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

DATASET_ID = "jsoc_aia_lev1_171_spike_pixel_index_i32"
SERIES_ID = "spike_pixel_index_i32"
BLANK = -2147483648
NPIX = 4096 * 4096
MAX_RUNS = 3
YEARS = range(2010, 2027)


class Bad(Exception):
    pass


def cards_of(blob: bytes, pos: int):
    out = {}
    while True:
        if pos + 2880 > len(blob):
            raise Bad("truncated header")
        for k in range(36):
            c = blob[pos + 80 * k: pos + 80 * k + 80].decode("ascii")
            name = c[:8].strip()
            if name == "END":
                return out, pos + 2880
            if c[8:10] == "= " and name not in out:
                v = c[10:]
                if v.lstrip().startswith("'"):
                    v = v.lstrip()[1:]
                    v = v[:v.index("'")].strip()
                else:
                    v = v.split("/")[0].strip()
                out[name] = v
        pos += 2880


def csum(buf: bytes) -> int:
    total = 0
    for (w,) in struct.iter_unpack(">I", buf):
        total += w
    while total > 0xFFFFFFFF:
        total = (total >> 32) + (total & 0xFFFFFFFF)
    return total


def rdecomp(c: bytes, nx: int, nblock: int = 32) -> list[int]:
    """Byte-wise port of CFITSIO fits_rdecomp (int, BYTEPIX 4)."""
    fsbits, fsmax, bbits = 5, 25, 32
    if len(c) < 5:
        raise Bad("tile too short")
    try:
        lastpix = (c[0] << 24) | (c[1] << 16) | (c[2] << 8) | c[3]
        ci = 4
        b = c[ci]
        ci += 1
        nbits = 8
        out: list[int] = []
        i = 0
        while i < nx:
            nbits -= fsbits
            while nbits < 0:
                b = (b << 8) | c[ci]
                ci += 1
                nbits += 8
            fs = (b >> nbits) - 1
            b &= (1 << nbits) - 1
            imax = min(i + nblock, nx)
            if fs < 0:
                out.extend([lastpix] * (imax - i))
            elif fs == fsmax:
                for _ in range(i, imax):
                    k = bbits - nbits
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
                    lastpix = (lastpix + (~(diff >> 1) if diff & 1 else diff >> 1)) & 0xFFFFFFFF
                    out.append(lastpix)
            elif fs > fsmax:
                raise Bad("fs above fsmax")
            else:
                for _ in range(i, imax):
                    while b == 0:
                        nbits += 8
                        b = c[ci]
                        ci += 1
                    nzero = nbits - b.bit_length()
                    nbits -= nzero + 1
                    b ^= 1 << nbits
                    nbits -= fs
                    while nbits < 0:
                        b = (b << 8) | c[ci]
                        ci += 1
                        nbits += 8
                    diff = (nzero << fs) | (b >> nbits)
                    b &= (1 << nbits) - 1
                    lastpix = (lastpix + (~(diff >> 1) if diff & 1 else diff >> 1)) & 0xFFFFFFFF
                    out.append(lastpix)
            i = imax
    except IndexError as exc:
        raise Bad("Rice stream overrun") from exc
    if ci != len(c):
        raise Bad(f"Rice tile not fully consumed ({ci} of {len(c)} bytes)")
    return [v - 0x100000000 if v >= 0x80000000 else v for v in out]


def decode(blob: bytes):
    """Return (rows[3], nspikes) of a spikes.fits file."""
    if blob[:30] != b"SIMPLE  =                    T":
        raise Bad("not FITS")
    prim, p = cards_of(blob, 0)
    if prim.get("NAXIS") != "0" or p != 2880:
        raise Bad("primary HDU not empty")
    t, d = cards_of(blob, p)
    want = {"XTENSION": "BINTABLE", "BITPIX": "8", "NAXIS": "2", "NAXIS1": "8", "NAXIS2": "3",
            "TFIELDS": "1", "TTYPE1": "COMPRESSED_DATA", "ZIMAGE": "T", "ZBITPIX": "32", "ZNAXIS": "2",
            "ZNAXIS2": "3", "ZTILE2": "1", "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": "32",
            "ZNAME2": "BYTEPIX", "ZVAL2": "4", "BLANK": str(BLANK)}
    for key, val in want.items():
        if t.get(key) != val:
            raise Bad(f"{key}={t.get(key)!r}")
    for key in ("BZERO", "BSCALE", "ZQUANTIZ", "ZNAME3"):
        if key in t:
            raise Bad(f"unexpected {key}")
    nx = int(t["ZNAXIS1"])
    if t.get("ZTILE1") != t["ZNAXIS1"] or nx < 1:
        raise Bad("tile grid")
    pcount = int(t["PCOUNT"])
    end = d + 24 + pcount
    if len(blob) != d + -(-(24 + pcount) // 2880) * 2880 or any(blob[end:]):
        raise Bad("file length / padding")
    if str(csum(blob[d:])) != t.get("DATASUM"):
        raise Bad("DATASUM")
    if csum(blob[p:]) != 0xFFFFFFFF:
        raise Bad("CHECKSUM")
    rows = []
    for r in range(3):
        n, off = struct.unpack(">ii", blob[d + 8 * r: d + 8 * r + 8])
        if n < 5 or off < 0 or off + n > pcount:
            raise Bad("descriptor")
        rows.append(rdecomp(blob[d + 24 + off: d + 24 + off + n], nx))
    return rows, nx


def runs(a: list[int]) -> int:
    return 1 + sum(1 for i in range(1, len(a)) if a[i] < a[i - 1])


def policy(addr: list[int], nspikes: int) -> str:
    if len(addr) != nspikes:
        return "nspikes_mismatch"
    if BLANK in addr:
        return "blank_in_address_row"
    if min(addr) < 0 or max(addr) >= NPIX:
        return "address_out_of_range"
    if runs(addr) > MAX_RUNS:
        return "despike_run_structure"
    return ""


def tag(t_rec: str) -> str:
    return t_rec.replace("-", "").replace(":", "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    data = Path(a.data_dir)
    recipe = Path(a.recipe_dir)
    if sys.byteorder != "little":
        raise SystemExit("verify assumes a little-endian host")
    pins = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    status = {}
    st_path = data / "downloads" / DATASET_ID / "fetch_status.tsv"
    for r in csv.DictReader(open(st_path, newline=""), delimiter="\t"):
        status[r["t_rec"]] = r
    fits_dir = data / "downloads" / DATASET_ID / "fits"
    expected = {}
    skipped = {}
    for p in pins:
        st = status.get(p["t_rec"])
        f = fits_dir / f"aia171_{tag(p['t_rec'])}.fits"
        if st is None or st["status"] != "ok" or not f.is_file():
            skipped[p["t_rec"]] = "not_fetched"
            continue
        blob = f.read_bytes()
        if hashlib.sha256(blob).hexdigest() != st["sha256"] or len(blob) != int(st["size_bytes"]):
            raise SystemExit(f"FAIL {f.name}: local file differs from download receipt")
        try:
            rows, nx = decode(blob)
        except Bad as exc:
            skipped[p["t_rec"]] = f"invalid:{exc}"
            continue
        why = policy(rows[0], int(p["nspikes"]))
        if why:
            skipped[p["t_rec"]] = why
            continue
        expected[p["t_rec"]] = (p, rows[0])

    idx_path = data / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in open(idx_path) if line.strip()]
    if len(index) != len(expected):
        raise SystemExit(f"FAIL index rows {len(index)} != re-derived records {len(expected)}")
    seen = set()
    total_bytes = total_values = 0
    gmin, gmax = NPIX, -1
    years = set()
    for row in index:
        for key, val in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                         ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if row.get(key) != val:
                raise SystemExit(f"FAIL index {key}={row.get(key)!r} in {row.get('sample_path')}")
        t = row["t_rec"]
        if t in seen or t not in expected:
            raise SystemExit(f"FAIL index t_rec {t} duplicated or not re-derivable")
        seen.add(t)
        pin, addr = expected[t]
        want_path = f"samples/{DATASET_ID}/{SERIES_ID}/aia171_{tag(t)}.i32"
        if row["sample_path"] != want_path:
            raise SystemExit(f"FAIL sample_path {row['sample_path']} != {want_path}")
        raw = (data / want_path).read_bytes()
        if raw != array("i", addr).tobytes():
            raise SystemExit(f"FAIL {want_path}: bytes differ from independent decode")
        n = len(addr)
        if row["value_count"] != n or row["sample_size_bytes"] != 4 * n or len(raw) != 4 * n:
            raise SystemExit(f"FAIL {want_path}: size fields")
        lo, hi = min(addr), max(addr)
        if row["min"] != lo or row["max"] != hi or row["ascending_runs"] != runs(addr):
            raise SystemExit(f"FAIL {want_path}: min/max/runs fields")
        if row["fsn"] != int(pin["fsn"]) or row["nspikes"] != int(pin["nspikes"]):
            raise SystemExit(f"FAIL {want_path}: fsn/nspikes")
        if n > 1 and lo == hi:
            raise SystemExit(f"FAIL {want_path}: constant sample")
        total_bytes += len(raw)
        total_values += n
        gmin, gmax = min(gmin, lo), max(gmax, hi)
        years.add(int(t[:4]))
    on_disk = sorted(p.name for p in (data / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if len(on_disk) != len(index):
        raise SystemExit(f"FAIL {len(on_disk)} sample files on disk vs {len(index)} index rows")

    man = tomllib.loads((recipe / "manifest.toml").read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total_bytes:
        raise SystemExit(f"FAIL manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
                         f"!= realized {len(index)}/{total_bytes}")
    if len(skipped) * 20 > len(pins):
        raise SystemExit(f"FAIL {len(skipped)} of {len(pins)} pinned records skipped (> 5%)")
    missing_years = [y for y in YEARS if y not in years]
    if missing_years:
        raise SystemExit(f"FAIL scope: years without samples {missing_years}")
    if gmin > 100000 or gmax < NPIX - 100000:
        raise SystemExit(f"FAIL degenerate address domain [{gmin}, {gmax}]")
    counts = sorted(r["value_count"] for r in index)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    reasons = {}
    for why in skipped.values():
        reasons[why.split(":")[0]] = reasons.get(why.split(":")[0], 0) + 1
    print(f"verify ok samples={len(index)} values={total_values} bytes={total_bytes} median_values={median} "
          f"min_values={counts[0]} max_values={counts[-1]} years={min(years)}..{max(years)} "
          f"address_domain=[{gmin},{gmax}] skipped={len(skipped)} reasons={json.dumps(reasons, sort_keys=True)}")


if __name__ == "__main__":
    main()
