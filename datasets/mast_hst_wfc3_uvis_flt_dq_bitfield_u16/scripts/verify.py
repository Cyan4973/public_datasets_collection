#!/usr/bin/env python3
"""Independent verification of the HST WFC3/UVIS FLT DQ samples (does NOT import hst_dq).

  verify.py --data-dir <DATA_ROOT> --recipe-dir <RECIPE_DIR>

- re-reads the local range pieces with its own FITS card reader and offset arithmetic
  (block-by-block header scan, NAXIS/BITPIX data length, 2880 padding) and requires the DQ data
  offsets to equal the sources.tsv pins
- re-decodes each DQ unit via array('h') + byteswap (build uses byte-plane slicing), rejects
  negative words, and byte-compares with the emitted sample
- recomputes zero count, min/max, distinct count and per-bit counts and compares them with the
  index; rejects constant images, < 6 distinct words, any wf3rej CR bit 8192, no AstroDrizzle
  CR bit 4096, and duplicate samples
- checks scope: 24 exposures, two per calendar year 2009..2020, 24 distinct proposals, one
  CAL_VER, both chips of each exposure, SHA-256s equal to download_plan.tsv (and frozen pins)
- checks the manifest sample_count and total_size_bytes and the index schema
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "mast_hst_wfc3_uvis_flt_dq_bitfield_u16"
SERIES_ID = "wfc3_uvis_flt_chip_dq_bitfield_u16"
W, H = 4096, 2051
NVAL = W * H
YEARS = list(range(2009, 2021))
PER_YEAR = 2
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                  "endianness", "element_size_bytes", "sample_size_bytes", "value_count")


class VerifyError(Exception):
    pass


def _cards(block_bytes: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    for i in range(0, len(block_bytes), 80):
        c = block_bytes[i:i + 80].decode("ascii")
        if c[8:10] != "= ":
            continue
        k = c[:8].strip()
        v = c[10:]
        if v.lstrip().startswith("'"):
            v = v.lstrip()[1:].split("'", 1)[0].strip()
        else:
            v = v.split("/", 1)[0].strip()
        out.setdefault(k, v)
    return out


def _read_header(buf: bytes, pos: int) -> tuple[dict[str, str], int]:
    """Scan 2880-byte blocks from pos until a block holding the END card; return cards, length."""
    end = pos
    while True:
        block = buf[end:end + 2880]
        if len(block) != 2880:
            raise VerifyError("header runs past the fetched piece")
        end += 2880
        found = any(block[i:i + 80].rstrip() == b"END" for i in range(0, 2880, 80))
        if found:
            return _cards(buf[pos:end]), end - pos


def walk_independent(pieces: dict[str, tuple[int, bytes]]) -> tuple[int, int]:
    """pieces: name -> (file offset, bytes). Return (dq1 data offset, dq2 data offset)."""
    def locate(off: int) -> tuple[bytes, int]:
        for start, data in pieces.values():
            if start <= off < start + len(data):
                return data, off - start
        raise VerifyError(f"offset {off} not covered by any piece")

    buf, rel = locate(0)
    prim, plen = _read_header(buf, rel)
    for k, v in (("INSTRUME", "WFC3"), ("DETECTOR", "UVIS"), ("SUBARRAY", "F"), ("NAXIS", "0"),
                 ("ASN_MTYP", "EXP-DTH"), ("CRCORR", "OMIT"), ("OBSTYPE", "IMAGING")):
        if prim.get(k) != v:
            raise VerifyError(f"primary {k}={prim.get(k)!r}")
    if prim.get("FILTER") not in ("F606W", "F814W"):
        raise VerifyError(f"primary FILTER={prim.get('FILTER')!r}")
    off = plen
    dq_offsets = []
    for expect_chip in (2, 1):
        for name in ("SCI", "ERR", "DQ"):
            buf, rel = locate(off)
            cards, hlen = _read_header(buf, rel)
            if cards.get("EXTNAME") != name or cards.get("XTENSION") != "IMAGE":
                raise VerifyError(f"HDU at {off}: EXTNAME={cards.get('EXTNAME')!r}")
            if (cards.get("NAXIS1"), cards.get("NAXIS2")) != (str(W), str(H)):
                raise VerifyError(f"{name} shape {cards.get('NAXIS1')}x{cards.get('NAXIS2')}")
            if cards.get("CCDCHIP", str(expect_chip)) != str(expect_chip):
                raise VerifyError(f"{name} CCDCHIP={cards.get('CCDCHIP')!r}")
            bitpix = int(cards["BITPIX"])
            if name == "DQ":
                if bitpix != 16 or "BZERO" in cards or "BSCALE" in cards:
                    raise VerifyError("DQ is not plain BITPIX 16")
                dq_offsets.append(off + hlen)
            nbytes = W * H * abs(bitpix) // 8
            off += hlen + -(-nbytes // 2880) * 2880
    return dq_offsets[0], dq_offsets[1]


def decode_independent(raw: bytes) -> bytes:
    a = array.array("h")
    if a.itemsize != 2:
        raise VerifyError("platform short is not 2 bytes")
    a.frombytes(raw)
    if sys.byteorder == "little":
        a.byteswap()          # big-endian FITS -> native
    if min(a) < 0:
        raise VerifyError("negative DQ word")
    if sys.byteorder == "big":
        a.byteswap()          # native big -> little-endian output
    return a.tobytes()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as h:
        sources = list(csv.DictReader(h, delimiter="\t"))
    dl = data / "downloads" / DATASET_ID
    with (dl / "download_plan.tsv").open(encoding="utf-8", newline="") as h:
        plan = {r["filename"]: r for r in csv.DictReader(h, delimiter="\t")}
    index_rows = [json.loads(line) for line in
                  (data / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines()
                  if line.strip()]
    by_path = {r["sample_path"]: r for r in index_rows}
    if len(by_path) != len(index_rows):
        raise VerifyError("duplicate sample_path in index")

    # Scope.
    years = sorted(int(r["year"]) for r in sources)
    if years != sorted(YEARS * PER_YEAR):
        raise VerifyError(f"years {years} != {PER_YEAR} per year {YEARS[0]}..{YEARS[-1]}")
    for r in sources:
        if r["date_obs"][:4] != r["year"]:
            raise VerifyError(f"{r['filename']}: DATE-OBS {r['date_obs']} outside year {r['year']}")
    if len({r["proposal"] for r in sources}) != len(sources):
        raise VerifyError("a proposal appears twice")
    if len({r["cal_ver"] for r in sources}) != 1:
        raise VerifyError("more than one CAL_VER")
    if set(plan) != {r["filename"] for r in sources}:
        raise VerifyError("download_plan does not match sources.tsv")

    seen_sha: set[str] = set()
    checked = 0
    total_bytes = 0
    zero_fracs = []
    for src in sources:
        fn = src["filename"]
        pdir = dl / "pieces" / fn[:-len(".fits")]
        g = {k: int(src[k]) for k in ("sci1_data_offset", "err1_header_offset", "dq1_header_offset",
                                      "sci2_header_offset", "err2_header_offset", "dq2_header_offset",
                                      "dq1_data_offset", "dq2_data_offset")}
        pieces = {
            "a": (0, (pdir / "a.bin").read_bytes()),
            "b": (g["err1_header_offset"], (pdir / "b.bin").read_bytes()),
            "dq1": (g["dq1_header_offset"], (pdir / "dq1.bin").read_bytes()),
            "d": (g["sci2_header_offset"], (pdir / "d.bin").read_bytes()),
            "e": (g["err2_header_offset"], (pdir / "e.bin").read_bytes()),
            "dq2": (g["dq2_header_offset"], (pdir / "dq2.bin").read_bytes()),
        }
        if len(pieces["a"][1]) != g["sci1_data_offset"]:
            raise VerifyError(f"{fn}: piece a length")
        d1, d2 = walk_independent(pieces)
        if (d1, d2) != (g["dq1_data_offset"], g["dq2_data_offset"]):
            raise VerifyError(f"{fn}: DQ offsets {d1},{d2} differ from pins")
        prim = _read_header(pieces["a"][1], 0)[0]
        if prim.get("CAL_VER") != src["cal_ver"] or prim.get("FILENAME") != fn:
            raise VerifyError(f"{fn}: primary CAL_VER/FILENAME differ from pins")
        exptime = float(prim["EXPTIME"])
        if not 340.0 <= exptime <= 720.0:
            raise VerifyError(f"{fn}: EXPTIME {exptime}")
        for name, chip, ext in (("dq1", 2, 3), ("dq2", 1, 6)):
            start, blob = pieces[name]
            raw = blob[g[f"{name}_data_offset"] - start:]
            if len(raw) != NVAL * 2:
                raise VerifyError(f"{fn} {name}: {len(raw)} bytes")
            digest = hashlib.sha256(raw).hexdigest()
            if digest != plan[fn][f"{name}_sha256"]:
                raise VerifyError(f"{fn} {name}: SHA-256 differs from download_plan")
            if src.get(f"{name}_sha256") and digest != src[f"{name}_sha256"]:
                raise VerifyError(f"{fn} {name}: SHA-256 differs from frozen pin")
            le = decode_independent(raw)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{fn[:9]}_ccdchip{chip}.u16"
            row = by_path.get(rel)
            if row is None:
                raise VerifyError(f"{rel} missing from index")
            sample = (data / rel).read_bytes()
            if sample != le:
                raise VerifyError(f"{rel}: bytes differ from independent decode")
            sha = hashlib.sha256(sample).hexdigest()
            if sha in seen_sha:
                raise VerifyError(f"{rel}: duplicate sample")
            seen_sha.add(sha)
            words = array.array("H")
            words.frombytes(sample)
            if sys.byteorder == "big":
                words.byteswap()
            cnt = Counter(words)
            zero = cnt.get(0, 0)
            lo, hi = min(cnt), max(cnt)
            bit4096 = sum(n for v, n in cnt.items() if v & 4096)
            bit8192 = sum(n for v, n in cnt.items() if v & 8192)
            if lo == hi or len(cnt) < 6:
                raise VerifyError(f"{rel}: degenerate ({len(cnt)} distinct)")
            if hi >= 32768 or bit8192 or not bit4096:
                raise VerifyError(f"{rel}: CR-flag regime violated (8192={bit8192}, 4096={bit4096})")
            for k in REQUIRED_INDEX:
                if k not in row:
                    raise VerifyError(f"{rel}: index lacks {k}")
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                    "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                    "sample_size_bytes": NVAL * 2, "value_count": NVAL, "zero_count": zero,
                    "minimum": lo, "maximum": hi, "distinct_values": len(cnt), "ccdchip": chip,
                    "fits_extension": ext, "source_file": fn, "sample_sha256": sha,
                    "dq_data_sha256": digest, "cal_ver": src["cal_ver"], "year": int(src["year"])}
            for k, v in want.items():
                if row.get(k) != v:
                    raise VerifyError(f"{rel}: index {k}={row.get(k)!r}, recomputed {v!r}")
            if row["bit_counts"].get("4096") != bit4096:
                raise VerifyError(f"{rel}: index bit 4096 count mismatch")
            checked += 1
            total_bytes += len(sample)
            zero_fracs.append(zero / NVAL)
    if checked != len(index_rows) or checked != 2 * len(sources):
        raise VerifyError(f"checked {checked} samples, index has {len(index_rows)}")
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    if len(on_disk) != checked:
        raise VerifyError(f"{len(on_disk)} files on disk, {checked} verified")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise VerifyError("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != checked or s["total_size_bytes"] != total_bytes:
        raise VerifyError(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != "
                          f"realized {checked}/{total_bytes}")
    zero_fracs.sort()
    print(f"verify_ok samples={checked} bytes={total_bytes} files={len(sources)} "
          f"zero_fraction min={zero_fracs[0]:.4f} median={zero_fracs[len(zero_fracs) // 2]:.4f} "
          f"max={zero_fracs[-1]:.4f}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (VerifyError, KeyError, ValueError, OSError) as exc:
        print(f"verify failed: {exc}", file=sys.stderr)
        sys.exit(1)
