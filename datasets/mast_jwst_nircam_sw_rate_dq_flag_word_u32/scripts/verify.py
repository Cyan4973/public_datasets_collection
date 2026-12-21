#!/usr/bin/env python3
"""Independent verification of the NIRCam SW rate DQ samples.

Does NOT import jwst_dq.py: it has its own FITS card reader and HDU-offset arithmetic, decodes
the DQ data unit by a different method (array byteswap of the raw words, then a big-integer XOR
comparison with the stored file against the 0x80000000 mask) and recomputes every statistic
from the stored little-endian uint32 values.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "mast_jwst_nircam_sw_rate_dq_flag_word_u32"
SERIES_ID = "nircam_sw_full_rate_dq_flag_word_u32"
N = 2048
VALUES = N * N
NBYTES = VALUES * 4
BORDER = VALUES - (N - 8) * (N - 8)  # 4-pixel reference border of the H2RG frame
MAX_ZERO = 0.92
MIN_DISTINCT = 8
EXPECTED_SAMPLES = 48
MIN_PER_DETECTOR = 4
DETECTORS = {"NRCA1", "NRCA2", "NRCA3", "NRCA4", "NRCB1", "NRCB2", "NRCB3", "NRCB4"}
MASK_INT = int.from_bytes(b"\x00\x00\x00\x80" * VALUES, "little")


def cards_of(buf: bytes, start: int) -> tuple[dict, int]:
    """Read 80-byte cards from `start` until END; return (key->raw value text, padded length)."""
    out = {}
    i = start
    while True:
        card = buf[i:i + 80]
        if len(card) < 80:
            raise SystemExit(f"header at {start} runs off the fetched bytes")
        i += 80
        key = card[:8].decode("ascii").strip()
        if key == "END":
            break
        if card[8:10] == b"= " and key not in out:
            val = card[10:].decode("ascii")
            if val.lstrip().startswith("'"):
                val = val.lstrip()[1:].split("'", 1)[0].strip()
            else:
                val = val.split("/", 1)[0].strip()
            out[key] = val
    length = -(-(i - start) // 2880) * 2880
    return out, length


def num(cards: dict, key: str) -> float:
    return float(cards[key])


def image_bytes(cards: dict) -> int:
    return abs(int(num(cards, "BITPIX"))) // 8 * int(num(cards, "NAXIS1")) * int(num(cards, "NAXIS2"))


def pad(n: int) -> int:
    return -(-n // 2880) * 2880


def check_image(cards: dict, extname: str, bitpix: int, what: str) -> None:
    if cards.get("XTENSION") != "IMAGE" or cards.get("EXTNAME") != extname:
        raise SystemExit(f"{what}: expected IMAGE {extname}, got {cards.get('XTENSION')} {cards.get('EXTNAME')}")
    if int(num(cards, "BITPIX")) != bitpix or int(num(cards, "NAXIS")) != 2 \
            or int(num(cards, "NAXIS1")) != N or int(num(cards, "NAXIS2")) != N:
        raise SystemExit(f"{what}: {extname} geometry/BITPIX mismatch")


def rederive(piece_dir: Path, src: dict) -> tuple[bytes, dict]:
    a = (piece_dir / "a.bin").read_bytes()
    b = (piece_dir / "b.bin").read_bytes()
    dq = (piece_dir / "dq.bin").read_bytes()
    name = src["filename"]
    primary, plen = cards_of(a, 0)
    want = {"TELESCOP": "JWST", "INSTRUME": "NIRCAM", "EXP_TYPE": "NRC_IMAGE", "SUBARRAY": "FULL",
            "CHANNEL": "SHORT", "FILENAME": name}
    for k, v in want.items():
        if primary.get(k) != v:
            raise SystemExit(f"{name}: primary {k}={primary.get(k)!r} != {v!r}")
    if primary.get("DETECTOR") not in DETECTORS or primary.get("DETECTOR") != src["detector"]:
        raise SystemExit(f"{name}: DETECTOR {primary.get('DETECTOR')!r}")
    if primary.get("PUPIL") not in ("CLEAR", "F162M", "F164N"):
        raise SystemExit(f"{name}: PUPIL {primary.get('PUPIL')!r}")
    if int(num(primary, "SUBSIZE1")) != N or int(num(primary, "SUBSIZE2")) != N:
        raise SystemExit(f"{name}: SUBSIZE not 2048")
    sci, slen = cards_of(a, plen)
    check_image(sci, "SCI", -32, name)
    if plen + slen != len(a):
        raise SystemExit(f"{name}: piece a does not end at the SCI data unit")
    err_off = plen + slen + pad(image_bytes(sci))
    if err_off != int(src["err_header_offset"]):
        raise SystemExit(f"{name}: computed ERR offset {err_off} != pinned {src['err_header_offset']}")
    err, elen = cards_of(b, 0)
    check_image(err, "ERR", -32, name)
    if elen != len(b):
        raise SystemExit(f"{name}: piece b is not exactly the ERR header")
    dq_off = err_off + elen + pad(image_bytes(err))
    if dq_off != int(src["dq_header_offset"]):
        raise SystemExit(f"{name}: computed DQ offset {dq_off} != pinned {src['dq_header_offset']}")
    dqh, dlen = cards_of(dq, 0)
    check_image(dqh, "DQ", 32, name)
    if num(dqh, "BZERO") != 2147483648.0 or num(dqh, "BSCALE") != 1.0 or "BLANK" in dqh:
        raise SystemExit(f"{name}: DQ BZERO/BSCALE/BLANK not the unsigned-32 convention")
    raw = dq[dlen:]
    if len(raw) != NBYTES:
        raise SystemExit(f"{name}: DQ data {len(raw)} bytes")
    return raw, primary


def border_ok(v: array) -> bool:
    bit = 1 << 31
    for r in list(range(4)) + list(range(N - 4, N)):
        if min(x & bit for x in v[r * N:(r + 1) * N]) == 0:
            return False
    for r in range(4, N - 4):
        row = v[r * N:(r + 1) * N]
        if not all(x & bit for x in row[:4]) or not all(x & bit for x in row[N - 4:]):
            return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    args = ap.parse_args()
    data = args.data_dir
    with (args.recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as h:
        sources = list(csv.DictReader(h, delimiter="\t"))
    manifest = tomllib.loads((args.recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one DQ series")
    series = series[0]
    plan_path = data / "downloads" / DATASET_ID / "download_plan.tsv"
    with plan_path.open(encoding="utf-8", newline="") as h:
        plan = {r["filename"]: r for r in csv.DictReader(h, delimiter="\t")}
    index_path = data / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_file = {r["source_file"]: r for r in rows}
    if len(sources) != EXPECTED_SAMPLES or len(rows) != EXPECTED_SAMPLES or len(by_file) != EXPECTED_SAMPLES:
        raise SystemExit(f"expected {EXPECTED_SAMPLES} sources/rows, got {len(sources)}/{len(rows)}")
    sample_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if len(on_disk) != EXPECTED_SAMPLES:
        raise SystemExit(f"{len(on_disk)} files in {sample_dir}, expected {EXPECTED_SAMPLES}")

    hashes = {}
    programs = set()
    detectors = collections.Counter()
    zero_fracs = []
    total = 0
    for src in sources:
        name = src["filename"]
        piece_dir = data / "downloads" / DATASET_ID / "pieces" / name[:-len(".fits")]
        dq_piece = (piece_dir / "dq.bin").read_bytes()
        digest = hashlib.sha256(dq_piece).hexdigest()
        if plan[name]["dq_piece_sha256"] != digest or (src["dq_sha256"] and src["dq_sha256"] != digest):
            raise SystemExit(f"{name}: DQ piece SHA-256 differs from download_plan/sources pin")
        raw, primary = rederive(piece_dir, src)
        row = by_file[name]
        sample_path = data / row["sample_path"]
        stored = sample_path.read_bytes()
        if len(stored) != NBYTES:
            raise SystemExit(f"{name}: stored sample has {len(stored)} bytes")
        words = array("I")
        words.frombytes(raw)
        if sys.byteorder == "little":
            words.byteswap()  # now native = raw two's-complement bits of each big-endian word
        if int.from_bytes(words.tobytes(), "little") ^ int.from_bytes(stored, "little") != MASK_INT:
            raise SystemExit(f"{name}: stored sample is not raw ^ 0x80000000 (BZERO 2**31) of the DQ unit")
        v = array("I")
        v.frombytes(stored)
        if sys.byteorder == "big":
            v.byteswap()
        counts = collections.Counter(v)
        zero = counts.get(0, 0) / VALUES
        if zero > MAX_ZERO:
            raise SystemExit(f"{name}: zero fraction {zero:.4f} > {MAX_ZERO}")
        if len(counts) < MIN_DISTINCT:
            raise SystemExit(f"{name}: only {len(counts)} distinct DQ words")
        bits = [0] * 32
        for word, c in counts.items():
            for k in range(32):
                if word >> k & 1:
                    bits[k] += c
        if bits[31] != BORDER or not border_ok(v):
            raise SystemExit(f"{name}: REFERENCE_PIXEL bit 31 is not exactly the 4-pixel border ({bits[31]})")
        if bits[2] == 0:
            raise SystemExit(f"{name}: no JUMP_DET (bit 2) pixel at all; not a ramp-fitted exposure")
        sha = hashlib.sha256(stored).hexdigest()
        if sha in hashes:
            raise SystemExit(f"{name}: sample identical to {hashes[sha]}")
        hashes[sha] = name
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": NBYTES,
            "value_count": VALUES, "role": "primary", "minimum": min(v), "maximum": max(v),
            "distinct_values": len(counts), "zero_count": counts.get(0, 0), "sha256": sha,
            "bit_counts": bits, "detector": primary["DETECTOR"], "program": primary["PROGRAM"],
        }
        for k, want in expect.items():
            if row.get(k) != want:
                raise SystemExit(f"{name}: index {k}={row.get(k)!r} != recomputed {want!r}")
        if not row["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            raise SystemExit(f"{name}: unexpected sample_path {row['sample_path']}")
        programs.add(primary["PROGRAM"])
        detectors[primary["DETECTOR"]] += 1
        zero_fracs.append(zero)
        total += len(stored)
        print(f"ok {name} det={primary['DETECTOR']} filt={primary.get('FILTER')} eff={primary.get('EFFEXPTM')} "
              f"zero={zero:.4f} jump={bits[2] / VALUES:.4f} distinct={len(counts)} max={max(v)}")

    if len(programs) != EXPECTED_SAMPLES:
        raise SystemExit(f"{len(programs)} distinct programs; one exposure per program expected")
    if set(detectors) != DETECTORS or min(detectors.values()) < MIN_PER_DETECTOR:
        raise SystemExit(f"detector coverage {dict(detectors)}")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != {len(rows)}/{total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output above 1 GB")
    zero_fracs.sort()
    print(f"verify summary samples={len(rows)} bytes={total} programs={len(programs)} detectors={dict(sorted(detectors.items()))} "
          f"zero_fraction min={zero_fracs[0]:.4f} median={zero_fracs[len(zero_fracs) // 2]:.4f} max={zero_fracs[-1]:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
