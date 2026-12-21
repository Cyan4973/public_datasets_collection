#!/usr/bin/env python3
"""Build helper for igsr_1kg_grch38_strict_accessibility_mask_codes_u8.

Subcommands:
  self-test                      decode a synthetic mask FASTA (positive and negative cases)
  check-gz <file.gz> <chrom>     download-time semantic check of one StrictMask FASTA
  build                          decode every pinned chromosome into one raw uint8 sample

The mask letters (N, 0, L, P, H, Z, Q) are written unchanged as their ASCII
byte values; only the FASTA header line and the newline characters are
removed. Pure standard library.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

DATASET_ID = "igsr_1kg_grch38_strict_accessibility_mask_codes_u8"
SERIES_ID = "strict_mask_status_u8"
ALPHABET = b"N0LPHZQ"
HEADER_CLASSES = ("N", "L", "H", "Z", "Q", "P")  # order printed in the header
HEADER_RE = re.compile(
    rb">(chr[0-9]+) \[([0-9]+) bases - ([0-9]+) are N, ([0-9]+) are L, ([0-9]+) are H, "
    rb"([0-9]+) are Z, ([0-9]+) are Q, ([0-9]+) are P\]\n"
)
CHUNK = 1 << 24


class MaskError(Exception):
    pass


def parse_header(line: bytes, chrom: str) -> dict:
    m = HEADER_RE.fullmatch(line)
    if not m:
        raise MaskError(f"{chrom}: unexpected FASTA header {line[:160]!r}")
    if m.group(1).decode() != chrom:
        raise MaskError(f"{chrom}: header names {m.group(1).decode()}")
    vals = [int(x) for x in m.groups()[1:]]
    bases = vals[0]
    counts = dict(zip(HEADER_CLASSES, vals[1:]))
    zero = bases - sum(counts.values())
    if zero < 0:
        raise MaskError(f"{chrom}: header class counts exceed base count")
    counts["0"] = zero
    return {"bases": bases, "counts": counts}


def load_pins(recipe_dir: Path) -> list[dict]:
    rows = []
    lines = (recipe_dir / "chromosomes.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    for line in lines[1:]:
        if not line.strip():
            continue
        rec = dict(zip(head, line.split("\t")))
        rows.append(rec)
    return rows


def decode(gz_path: Path, chrom: str, out_path: Path | None) -> dict:
    """Stream-decode one mask FASTA. Returns header info and realized stats."""
    counts = {chr(b): 0 for b in ALPHABET}
    total = 0
    sha = hashlib.sha256()
    out = open(out_path, "wb") if out_path is not None else None
    try:
        with gzip.open(gz_path, "rb") as fh:
            header_line = fh.readline()
            info = parse_header(header_line, chrom)
            while True:
                chunk = fh.read(CHUNK)
                if not chunk:
                    break
                if b">" in chunk:
                    raise MaskError(f"{chrom}: more than one FASTA record")
                seq = chunk.translate(None, b"\n")
                bad = seq.translate(None, ALPHABET)
                if bad:
                    raise MaskError(f"{chrom}: byte {bad[:1]!r} outside the mask alphabet")
                for b in ALPHABET:
                    counts[chr(b)] += seq.count(bytes([b]))
                total += len(seq)
                sha.update(seq)
                if out is not None:
                    out.write(seq)
    finally:
        if out is not None:
            out.close()
    if total != info["bases"]:
        raise MaskError(f"{chrom}: decoded {total} bases, header says {info['bases']}")
    for k, v in info["counts"].items():
        if counts[k] != v:
            raise MaskError(f"{chrom}: class {k!r} decoded {counts[k]} != header {v}")
    return {"header": info, "counts": counts, "bases": total, "sha256": sha.hexdigest()}


def check_gz(gz_path: Path, chrom: str, recipe_dir: Path) -> None:
    pins = {r["chrom"]: r for r in load_pins(recipe_dir)}
    if chrom not in pins:
        raise MaskError(f"{chrom}: not pinned")
    res = decode(gz_path, chrom, None)
    pin = pins[chrom]
    if res["bases"] != int(pin["bases"]):
        raise MaskError(f"{chrom}: bases {res['bases']} != pinned {pin['bases']}")
    for k in HEADER_CLASSES:
        if res["counts"][k] != int(pin[k]):
            raise MaskError(f"{chrom}: class {k} {res['counts'][k]} != pinned {pin[k]}")
    print(f"check_gz_ok {chrom} bases={res['bases']} P={res['counts']['P']} N={res['counts']['N']}")


def build(recipe_dir: Path, data_root: Path) -> None:
    dl = data_root / "downloads" / DATASET_ID / "StrictMask"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    flt_dir.mkdir(parents=True, exist_ok=True)
    pins = load_pins(recipe_dir)
    if [p["chrom"] for p in pins] != [f"chr{i}" for i in range(12, 23)]:
        raise MaskError("chromosomes.tsv must list chr12..chr22 in order")
    for stale in out_dir.iterdir():
        if stale.name not in {f"{p['chrom']}.u8" for p in pins}:
            stale.unlink()
    rows = []
    stats = []
    for pin in pins:
        chrom = pin["chrom"]
        gz = dl / f"20160622.{chrom}.mask.fasta.gz"
        if not gz.is_file() or gz.stat().st_size != int(pin["gz_bytes"]):
            raise MaskError(f"{chrom}: missing or wrong-size local file {gz}")
        h = hashlib.sha256()
        with open(gz, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        if h.hexdigest() != pin["gz_sha256"]:
            raise MaskError(f"{chrom}: sha256 mismatch on local {gz.name}")
        final = out_dir / f"{chrom}.u8"
        tmp = out_dir / f".{chrom}.u8.tmp"
        res = decode(gz, chrom, tmp)
        os.replace(tmp, final)
        size = final.stat().st_size
        present = [b for b in ALPHABET if res["counts"][chr(b)] > 0]
        top = max(res["counts"].values()) / res["bases"]
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": final.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": size,
            "value_count": res["bases"],
            "min": min(present),
            "max": max(present),
            "chrom": chrom,
            "reference": "GRCh38",
            "source_file": f"StrictMask/{gz.name}",
            "source_sha256": pin["gz_sha256"],
            "symbol_counts": res["counts"],
            "max_symbol_share": round(top, 6),
            "sample_sha256": res["sha256"],
        }
        rows.append(row)
        stats.append({"chrom": chrom, "bases": res["bases"], "counts": res["counts"], "max_symbol_share": round(top, 6)})
        print(f"built {chrom} bases={res['bases']} P_share={res['counts']['P'] / res['bases']:.4f} N_share={res['counts']['N'] / res['bases']:.4f}")
    tmp_idx = idx_dir / "samples.jsonl.tmp"
    with open(tmp_idx, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp_idx, idx_dir / "samples.jsonl")
    total = sum(r["sample_size_bytes"] for r in rows)
    (flt_dir / "build_stats.json").write_text(
        json.dumps({"samples": len(rows), "total_bytes": total, "per_chrom": stats}, indent=2) + "\n", encoding="utf-8"
    )
    print(f"samples={len(rows)} total_bytes={total}")


def self_test() -> None:
    import random

    rng = random.Random(7)
    seq = bytearray(b"N" * 120)
    for _ in range(40):
        seq += bytes([rng.choice(b"PPPPLHZQ0")]) * rng.randint(1, 90)
    seq += b"N" * 37
    seq = bytes(seq)
    counts = {chr(b): seq.count(bytes([b])) for b in ALPHABET}

    def make(path: Path, body: bytes, header_counts: dict, chrom: str = "chr21", width: int = 50) -> None:
        hdr = (
            f">{chrom} [{len(body)} bases - {header_counts['N']} are N, {header_counts['L']} are L, "
            f"{header_counts['H']} are H, {header_counts['Z']} are Z, {header_counts['Q']} are Q, "
            f"{header_counts['P']} are P]\n"
        ).encode()
        lines = b"".join(body[i:i + width] + b"\n" for i in range(0, len(body), width))
        with gzip.open(path, "wb") as fh:
            fh.write(hdr + lines)

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "ok.fa.gz"
        o = Path(td) / "ok.u8"
        make(p, seq, counts)
        res = decode(p, "chr21", o)
        assert o.read_bytes() == seq, "round trip mismatch"
        assert res["counts"] == counts, (res["counts"], counts)
        assert res["sha256"] == hashlib.sha256(seq).hexdigest()
        # negative: byte outside alphabet
        bad = seq[:200] + b"A" + seq[201:]
        make(p, bad, counts)
        try:
            decode(p, "chr21", None)
            raise AssertionError("bad byte accepted")
        except MaskError:
            pass
        # negative: header count mismatch
        wrong = dict(counts)
        wrong["P"] += 1
        wrong["Z"] -= 1
        make(p, seq, wrong)
        try:
            decode(p, "chr21", None)
            raise AssertionError("count mismatch accepted")
        except MaskError:
            pass
        # negative: wrong chromosome in header
        make(p, seq, counts, chrom="chr22")
        try:
            decode(p, "chr21", None)
            raise AssertionError("wrong chrom accepted")
        except MaskError:
            pass
    print("mask_build self-test ok")


def main(argv: list[str]) -> int:
    recipe_dir = Path(__file__).resolve().parent.parent
    try:
        if argv[:1] == ["self-test"]:
            self_test()
        elif argv[:1] == ["check-gz"] and len(argv) == 3:
            check_gz(Path(argv[1]), argv[2], recipe_dir)
        elif argv[:1] == ["build"] and len(argv) == 2:
            build(recipe_dir, Path(argv[1]))
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except MaskError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
